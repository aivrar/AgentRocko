"""copycache1: a job's copy cloned through the project's bare cache in the state root is the copy today's clone gives
(the same commit, tree, branch, refs and files), shares no object file with the cache, falls back to today's clone
with a fixed token when it can't be used, and is cleared by the idle pass. Real git, real repositories, real clones."""
from __future__ import annotations

import fcntl
import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_copy_cache as cc
from agent_rocko.cli_job_runner import _git, copy_parts, make_job_copy, read_job_copy_record

pytestmark = pytest.mark.skipif(os.name != "posix", reason="job copies are made on Linux")


@pytest.fixture(autouse=True)
def _fixed_dates(monkeypatch):
    # The base commit of a copy with uncommitted work is made at copy time; fixed dates make two copies comparable.
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2026-11-18T12:00:00+00:00")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-11-18T12:00:00+00:00")


def run(cwd, *args):
    return _git(Path(cwd), *args).decode()


def project(tmp_path) -> Path:
    root = tmp_path / "project"
    root.mkdir(parents=True)
    run(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("ignored.txt\n")
    (root / "a.txt").write_text("one\n")
    (root / "tool.sh").write_text("#!/bin/sh\necho hi\n")
    (root / "tool.sh").chmod(0o755)
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "first")
    run(root, "tag", "-a", "v1", "-m", "release one")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("two\n")
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "second")
    run(root, "branch", "feature")
    run(root, "tag", "light")
    (root / "a.txt").write_text("one, changed and not committed\n")  # The user's working state.
    (root / "new.txt").write_text("untracked\n")
    (root / "ignored.txt").write_text("ignored\n")
    return root


def picture(copy: Path) -> dict:
    """Everything a job sees of its copy: HEAD, its branch, refs, index, status and every file outside .git."""
    files = {}
    for folder, names, found in os.walk(copy):
        names[:] = [name for name in names if name != ".git"]
        for name in found:
            path = Path(folder) / name
            files[path.relative_to(copy).as_posix()] = (path.read_bytes(), os.stat(path).st_mode & 0o111)
    return {"head": run(copy, "rev-parse", "HEAD"), "branch": run(copy, "rev-parse", "--symbolic-full-name", "HEAD"),
            "tree": run(copy, "rev-parse", "HEAD^{tree}"), "refs": run(copy, "for-each-ref"),
            "remotes": run(copy, "remote"), "index": run(copy, "ls-files", "-s"),
            "status": run(copy, "status", "--porcelain"), "files": files,
            "record": {key: read_job_copy_record(copy)[key] for key in ("base", "tree")}}


def todays(root: Path, where: Path) -> dict:
    copy = make_job_copy(root, where / "today" / "copy")
    assert "cache" not in copy_parts(read_job_copy_record(copy)) or copy_parts(read_job_copy_record(copy))["cache"] == "off"
    return picture(copy)


def cached(root: Path, where: Path, cache_root: Path) -> tuple[str, Path]:
    copy = make_job_copy(root, where / "cached" / "copy", cache_root=cache_root)
    return copy_parts(read_job_copy_record(copy))["cache"], copy


def cache_refs(cache: Path) -> set:
    return set(run(cache, "for-each-ref", "--format=%(refname)").split())


def test_cold_and_warm_copies_through_the_cache_are_todays_copy(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    token, copy = cached(root, tmp_path / "1", cache_root)
    assert token == "built"
    assert picture(copy) == todays(root, tmp_path / "1")
    assert picture(copy)["remotes"] == ""
    cache = cache_root / (cc._key(root) + ".git")
    assert cache_refs(cache) == {"refs/heads/feature", "refs/heads/main", "refs/tags/light", "refs/tags/v1"}, (
        "fix 2: a new cache holds only the project's heads and tags")
    # The project moves on: a commit, a branch removed, a tag added, more working state.
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "third")
    run(root, "branch", "-D", "feature")
    run(root, "tag", "v3")
    run(root, "tag", "-d", "light")  # A tag removed, and one added on an old commit (no new commit brings it).
    run(root, "tag", "old", "v1^{}")
    (root / "sub" / "b.txt").write_text("two, changed\n")
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "used"
    assert picture(copy) == todays(root, tmp_path / "2")
    assert "refs/heads/feature" not in run(cache_root / (cc._key(root) + ".git"), "for-each-ref")  # Pruned.
    assert cache_refs(cache) == {"refs/ar-head", "refs/heads/main", "refs/tags/old", "refs/tags/v1", "refs/tags/v3"}
    # Another branch checked out in the project.
    run(root, "stash", "-q", "-u")
    run(root, "checkout", "-q", "-b", "other", "v1")
    token, copy = cached(root, tmp_path / "3", cache_root)
    assert token == "used"
    assert picture(copy) == todays(root, tmp_path / "3")
    assert picture(copy)["branch"].strip() == "refs/heads/other"
    # A detached HEAD on a commit no branch or tag holds.
    (root / "a.txt").write_text("detached work\n")
    run(root, "commit", "-q", "-am", "on other")
    run(root, "checkout", "-q", "--detach")
    run(root, "branch", "-D", "other")
    token, copy = cached(root, tmp_path / "4", cache_root)
    assert token == "used"
    assert picture(copy) == todays(root, tmp_path / "4")
    assert picture(copy)["branch"].strip() == "HEAD"


def test_a_copy_shares_no_object_file_with_the_cache(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cached(root, tmp_path / "1", cache_root)
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "used"
    cache_inodes = {os.stat(Path(folder) / name).st_ino
                    for folder, _, names in os.walk(cache_root / (cc._key(root) + ".git") / "objects") for name in names}
    copy_objects = [Path(folder) / name for folder, _, names in os.walk(copy / ".git" / "objects") for name in names]
    assert copy_objects and cache_inodes
    for path in copy_objects:
        assert os.stat(path).st_nlink == 1 and os.stat(path).st_ino not in cache_inodes, path


def test_two_copies_at_once_take_turns_on_the_lock(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    tokens, errors = [], []

    def one(name):
        try:
            tokens.append(cached(root, tmp_path / name, cache_root))
        except Exception as error:  # Reported below.
            errors.append(error)

    threads = [threading.Thread(target=one, args=(str(index),)) for index in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert sorted(token for token, _ in tokens) == ["built", "used", "used"]
    today = todays(root, tmp_path / "t")
    for _, copy in tokens:
        assert picture(copy) == today


def _holding(path: Path):
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor


def test_a_lock_held_longer_than_a_plain_clone_falls_back_to_todays_clone(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cached(root, tmp_path / "1", cache_root)
    cc.note_plain_clone(cache_root, root, 0.3)  # The wait adapts to this project's plain clone.
    held = _holding(cache_root / (cc._key(root) + ".lock"))
    try:
        token, copy = cached(root, tmp_path / "2", cache_root)
    finally:
        os.close(held)
    assert token == "fell_back_busy"
    assert picture(copy) == todays(root, tmp_path / "2")


def test_a_broken_cache_falls_back_and_is_built_again(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cached(root, tmp_path / "1", cache_root)
    cache = cache_root / (cc._key(root) + ".git")
    for folder, _, names in os.walk(cache / "objects"):
        for name in names:
            os.chmod(Path(folder) / name, 0o644)
            Path(folder, name).write_bytes(b"broken")
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "fell_back_fetch"
    assert not cache.exists()
    assert picture(copy) == todays(root, tmp_path / "2")
    token, copy = cached(root, tmp_path / "3", cache_root)
    assert token == "built"
    assert picture(copy) == todays(root, tmp_path / "3")


def test_a_copy_that_is_not_the_projects_head_is_removed_and_today_clones(tmp_path):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    copy = tmp_path / "x" / "copy"
    copy.parent.mkdir(parents=True)

    def wrong(cwd, *args):  # A clone from the cache that comes out on another commit.
        done = _git(cwd, *args)
        if args[:1] == ("clone",) and "--bare" not in args:
            _git(Path(args[-1]), "reset", "-q", "--hard", "HEAD~1")
        return done

    assert cc.clone_via_cache(root, copy, cache_root, git=wrong) == "fell_back_check"
    assert not copy.exists() and not (cache_root / (cc._key(root) + ".git")).exists()


def test_no_room_on_the_state_disk_falls_back_and_removes_the_cache(tmp_path, monkeypatch):
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cached(root, tmp_path / "1", cache_root)
    real = cc.shutil.disk_usage
    need = cc._object_bytes(_git, cache_root / (cc._key(root) + ".git"))
    monkeypatch.setattr(cc.shutil, "disk_usage", lambda path: real(path)._replace(free=2 * need - 1))
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "fell_back_room"
    assert not (cache_root / (cc._key(root) + ".git")).exists()
    assert picture(copy) == todays(root, tmp_path / "2")
    monkeypatch.setattr(cc.shutil, "disk_usage", real)
    assert cached(root, tmp_path / "3", cache_root)[0] == "built"


def test_no_room_after_the_fetch_falls_back_and_removes_the_cache(tmp_path, monkeypatch):
    # Fix 1 (point 5): room before the fetch, none for one more copy of the cache after it.
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cached(root, tmp_path / "1", cache_root)
    real, calls = cc.shutil.disk_usage, []

    def usage(path):
        calls.append(path)
        return real(path) if len(calls) == 1 else real(path)._replace(free=0)
    monkeypatch.setattr(cc.shutil, "disk_usage", usage)
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "fell_back_room" and len(calls) == 2
    assert not (cache_root / (cc._key(root) + ".git")).exists()
    assert picture(copy) == todays(root, tmp_path / "2")


def test_no_cache_root_or_one_on_a_windows_drive_is_todays_clone(tmp_path):
    root = project(tmp_path)
    copy = make_job_copy(root, tmp_path / "off" / "copy")
    assert copy_parts(read_job_copy_record(copy))["cache"] == "off"
    windows = Path("/mnt/z/ar-state") / cc.CACHE_DIR
    token, copy = cached(root, tmp_path / "w", windows)
    assert token == "fell_back_mount" and not Path("/mnt/z/ar-state").exists()
    assert picture(copy) == todays(root, tmp_path / "w")


def test_the_token_reaches_the_run_row_and_nothing_else_does():
    from agent_rocko.cli_job_fabric import _RUN_ROW_FIELDS, _copy_parts_of
    assert "copy_cache" in _RUN_ROW_FIELDS
    for token in cc.COPY_CACHE_TOKENS:
        assert copy_parts({"parts": {"cache": token, "clone_s": 0.5}}) == {"cache": token, "clone_s": 0.5}
        assert _copy_parts_of(SimpleNamespace(copy_parts={"cache": token, "clone_s": 0.5})) == {
            "copy_cache": token, "copy_clone_s": 0.5}
    assert copy_parts({"parts": {"cache": "/var/lib/agent-rocko/cli-job-cache/x.git"}}) == {}
    assert _copy_parts_of(SimpleNamespace(copy_parts={"cache": "/a/path"})) == {}


def test_the_idle_pass_clears_unused_caches_and_leaves_one_in_use(tmp_path):
    from agent_rocko.workspace_copy_retirement import _clear_job_copy_caches
    state = tmp_path / "state"
    authority = SimpleNamespace(database_path=state / "workspace" / "experiments.sqlite3")
    cache_root = cc.cache_root_of(state)
    old, recent, busy = project(tmp_path / "o"), project(tmp_path / "r"), project(tmp_path / "b")
    for name, root in (("o", old), ("r", recent), ("b", busy)):
        cached(root, tmp_path / ("c" + name), cache_root)
    (cache_root / "0123456789abcdef.part").mkdir()  # A half-built cache: AR's name, so it goes.
    # Fix 1 (point 3): what AR did not name is left alone, whatever its ending.
    (cache_root / "leftover.part").mkdir()
    (cache_root / "notes.git").mkdir()
    (cache_root / "readme.txt").write_text("not AR's\n")
    day = 86_400 * 10**9
    for root in (old, busy):
        os.utime(cache_root / (cc._key(root) + ".git") / cc.USED_STAMP, ns=(1, 1))
    held = _holding(cache_root / (cc._key(busy) + ".lock"))
    try:
        assert _clear_job_copy_caches(authority, 7, 8 * day) == 1
    finally:
        os.close(held)
    left = sorted(os.listdir(cache_root))
    assert cc._key(old) + ".git" not in left and "0123456789abcdef.part" not in left
    assert {"leftover.part", "notes.git", "readme.txt"} <= set(left)
    assert cc._key(recent) + ".git" in left and cc._key(busy) + ".git" in left
    assert cached(old, tmp_path / "again", cache_root)[0] == "built"  # A missing cache is rebuilt.


def test_the_clearing_pass_itself_clears_them(tmp_path, monkeypatch):
    from agent_rocko import workspace_copy_retirement as wcr
    state = tmp_path / "state"
    authority = SimpleNamespace(database_path=state / "workspace" / "experiments.sqlite3")
    root, cache_root = project(tmp_path), cc.cache_root_of(state)
    cached(root, tmp_path / "1", cache_root)
    os.utime(cache_root / (cc._key(root) + ".git") / cc.USED_STAMP, ns=(1, 1))
    monkeypatch.setattr(wcr, "_retired_rows", lambda authority: ([], []))
    monkeypatch.setattr(wcr, "copy_days", lambda authority: 7)
    rows = []
    monkeypatch.setattr(wcr, "_row", lambda *args: rows.append(args))
    result = wcr.retire_idle_copies(SimpleNamespace(workspace_experiments=authority), now_ns=8 * 86_400 * 10**9)
    assert result["caches_cleared"] == 1 and not (cache_root / (cc._key(root) + ".git")).exists()
    assert rows[-1][4]["caches_cleared"] == 1  # Counted on the pass's own row.


def test_a_cache_used_while_the_pass_waited_for_its_lock_stays(tmp_path, monkeypatch):
    # Fix 1 (point 4): the pass reads the used stamp again once it holds the lock.
    root, cache_root = project(tmp_path), cc.cache_root_of(tmp_path / "state")
    cached(root, tmp_path / "1", cache_root)
    stamp = cache_root / (cc._key(root) + ".git") / cc.USED_STAMP
    os.utime(stamp, ns=(1, 1))
    real = cc._locked

    def locked_after_a_copy(path, wait):
        os.utime(stamp)  # A copy used the cache between the pass's first read and its lock.
        return real(path, wait)
    monkeypatch.setattr(cc, "_locked", locked_after_a_copy)
    assert cc.clear_idle_caches(cache_root, 86_400 * 10**9) == 0
    assert (cache_root / (cc._key(root) + ".git")).is_dir()


@pytest.mark.parametrize("step, token", [("build", "fell_back_build"), ("fetch", "fell_back_fetch"),
                                         ("clone", "fell_back_clone")])
def test_a_git_past_its_time_limit_at_each_step_falls_back_to_todays_clone(tmp_path, monkeypatch, step, token):
    # Fix 1 (point 1): subprocess.TimeoutExpired (AR's git at its 600 s limit) at the cache's making, fetch or clone.
    from agent_rocko import cli_job_runner
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cache = cache_root / (cc._key(root) + ".git")
    real = cli_job_runner._git
    if step == "fetch":
        cached(root, tmp_path / "0", cache_root)  # Only a warm cache fetches.
    hits = {"build": lambda args: args[:1] == ("clone",) and "--bare" in args,
            "fetch": lambda args: "fetch" in args,
            "clone": lambda args: args[:1] == ("clone",) and str(cache) in args}[step]

    def late(cwd, *args, **more):
        if hits(args):
            if step == "clone":
                os.makedirs(args[-1])  # Part of a copy made before the limit (today's clone refuses a non-empty one).
                Path(args[-1], "partial").write_bytes(b"x")
            raise subprocess.TimeoutExpired(["git", step], 600)
        return real(cwd, *args, **more)
    monkeypatch.setattr(cli_job_runner, "_git", late)
    token_seen, copy = cached(root, tmp_path / "1", cache_root)
    monkeypatch.setattr(cli_job_runner, "_git", real)
    assert token_seen == token
    assert not os.path.lexists(cache) and not os.path.lexists(cache_root / (cc._key(root) + ".part"))
    assert picture(copy) == todays(root, tmp_path / "1")


def test_a_time_limit_the_cache_does_not_catch_is_still_todays_clone(tmp_path, monkeypatch):
    # Fix 1 (point 1): _make_job_copy's own catch: fell_back_error, no half copy, today's clone.
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    real = cc.clone_via_cache

    def late(project, copy, root, *, git):
        os.makedirs(copy)
        raise subprocess.TimeoutExpired(["git"], 600)
    monkeypatch.setattr(cc, "clone_via_cache", late)
    token, copy = cached(root, tmp_path / "1", cache_root)
    monkeypatch.setattr(cc, "clone_via_cache", real)
    assert token == "fell_back_error"
    assert picture(copy) == todays(root, tmp_path / "1")


def test_a_link_in_the_cache_s_place_is_removed_and_never_followed(tmp_path):
    # Fix 1 (point 2): a link at the cache root, the cache, its lock, its facts and its half-built folder; every
    # target unchanged.
    root = project(tmp_path)
    other = project(tmp_path / "other")
    refs, head = run(other, "for-each-ref"), run(other, "rev-parse", "HEAD")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("kept\n")
    cache_root = tmp_path / "state" / cc.CACHE_DIR
    cache_root.parent.mkdir()
    cache_root.symlink_to(elsewhere)
    token, copy = cached(root, tmp_path / "1", cache_root)
    assert token == "built" and cache_root.is_dir() and not cache_root.is_symlink()
    assert os.listdir(elsewhere) == []
    key = cc._key(root)
    for name, target in ((".git", other / ".git"), (".part", elsewhere), (".lock", victim), (".json", victim)):
        cc._remove(cache_root / (key + name))
        (cache_root / (key + name)).symlink_to(target)
    token, copy = cached(root, tmp_path / "2", cache_root)
    assert token == "built"
    assert picture(copy) == todays(root, tmp_path / "2")
    assert run(other, "for-each-ref") == refs and run(other, "rev-parse", "HEAD") == head, "never fetched into"
    assert os.listdir(elsewhere) == [] and victim.read_text() == "kept\n"
    for name in (".git", ".lock"):
        assert not (cache_root / (key + name)).is_symlink()
    assert not os.path.lexists(cache_root / (key + ".part"))
    cc.note_plain_clone(cache_root, root, 1.5)  # A facts link is replaced, never written through.
    assert victim.read_text() == "kept\n" and cc._lock_wait(cache_root, key) == 1.5


def test_through_make_job_copy_a_copy_not_on_the_projects_head_is_todays_clone(tmp_path, monkeypatch):
    # Fix 1 (point 7): the fallback runs after the cache's copy is removed (no "already exists").
    from agent_rocko import cli_job_runner
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    cache = cache_root / (cc._key(root) + ".git")
    real = cli_job_runner._git

    def wrong(cwd, *args, **more):
        done = real(cwd, *args, **more)
        if args[:1] == ("clone",) and str(cache) in args:
            real(Path(args[-1]), "reset", "-q", "--hard", "HEAD~1")
        return done
    monkeypatch.setattr(cli_job_runner, "_git", wrong)
    token, copy = cached(root, tmp_path / "1", cache_root)
    monkeypatch.setattr(cli_job_runner, "_git", real)
    assert token == "fell_back_check" and not cache.exists()
    assert picture(copy) == todays(root, tmp_path / "1")


def test_a_new_cache_holds_no_ref_but_the_project_s_heads_and_tags(tmp_path):
    # Fix 2: a bare clone may bring other refs (notes, replace refs); the build deletes them before a copy is cloned.
    root, cache_root = project(tmp_path), tmp_path / "state" / cc.CACHE_DIR
    first = run(root, "rev-parse", "v1^{}").strip()
    run(root, "notes", "add", "-m", "a note", "HEAD")
    run(root, "replace", first, run(root, "rev-parse", "feature").strip())
    run(root, "update-ref", "refs/ar-other/kept", "HEAD")
    assert {"refs/notes/commits", "refs/replace/" + first, "refs/ar-other/kept"} <= cache_refs(root)
    token, copy = cached(root, tmp_path / "1", cache_root)
    assert token == "built"
    assert cache_refs(cache_root / (cc._key(root) + ".git")) == {
        "refs/heads/feature", "refs/heads/main", "refs/tags/light", "refs/tags/v1"}
    assert picture(copy) == todays(root, tmp_path / "1")
    # Whatever a bare clone brings on another git version: a ref it left in the new cache is deleted.
    cc._remove(cache_root / (cc._key(root) + ".git"))

    def brings_more(cwd, *args, **more):
        done = _git(cwd, *args, **more)
        if args[:1] == ("clone",) and "--bare" in args:
            _git(Path(args[-1]), "update-ref", "refs/notes/commits", "HEAD")
            _git(Path(args[-1]), "update-ref", "refs/pull/1/head", "HEAD")
        return done
    copy = tmp_path / "2" / "copy"
    copy.parent.mkdir()
    assert cc.clone_via_cache(root, copy, cache_root, git=brings_more) == "built"
    assert cache_refs(cache_root / (cc._key(root) + ".git")) == {
        "refs/heads/feature", "refs/heads/main", "refs/tags/light", "refs/tags/v1"}
