"""copycache1 (road: the speed of every workflow step): a per-project bare cache of the project's git history in AR's
state root, so a job's copy is cloned from a local cache instead of from the project itself.

Before, every job copy cloned the whole project (`git clone --no-hardlinks`), and when the project is on a Windows drive
(/mnt/<letter>) that read the whole history across the mount each time. Now, for each project AR keeps one bare cache
at <state root>/cli-job-cache/<token>.git. A new cache is a bare clone of the project (`git clone --bare
--no-hardlinks`), the fastest first copy (every real task's project is new); any ref it holds outside refs/heads/ and
refs/tags/ is deleted at once (fix 2), so it holds what a warm one holds. Before each later copy the cache fetches what
is new in the project (heads, tags and HEAD). Either way it then takes the project's HEAD as its own (the branch, or
the detached commit). The job's copy is then cloned from the cache, still with --no-hardlinks,
so a copy never shares an object file with the cache. Everything after the clone (the working state carried from the
project, the lay, the base commit) is as before.

One lock per cache (an flock on <token>.lock, held for the fetch and the clone). Today's clone is used instead,
and the copy says why in one fixed token (COPY_CACHE_TOKENS), whenever:
- AR has no cache root for this copy (`off`), or the state root is on a Windows drive (`fell_back_mount`);
- the lock is held longer than this project's last measured plain clone took (`fell_back_busy`). Waiting longer would
  cost more than the clone it saves;
- the state disk lacks room for the cache plus one more copy of it, before the fetch, or for one more copy of it after
  the fetch (`fell_back_room`). There is no fixed size cap: the bound is the disk's free room at the time, and a cache
  that no longer fits is removed;
- making, fetching, cloning or the check fails, a git that ran past its time limit included (`fell_back_build`,
  `fell_back_fetch`, `fell_back_clone`, `fell_back_check`). The cache is removed, so the next copy builds it again.
  Anything else that fails on the way (the cache folder or its lock can't be made) is `fell_back_error`
  (cli_job_runner).
The check: the copy's HEAD commit, its branch (or detached) and its tree equal the project's own HEAD, read from the
project itself. A copy that fails it is removed before today's clone runs.

Links (fix 1, point 2): the cache root and each cache are real folders, never a link, read by lstat; a link in their
place, or in place of a lock, a facts file or a half-built cache, is removed (the link itself, never what it points at)
and the cache built anew. Lock and facts files are opened with O_NOFOLLOW. Only names AR makes (16 hex digits and .git,
.part, .lock, .json) are ever removed; anything else in the folder is left alone.

The cache is test data like every job copy: everything in cli-job-cache can be removed at any time. A missing cache is
rebuilt by the next copy. The idle clearing pass (workspace_copy_retirement) removes a cache unused for the project
copy days setting, when its lock is free and it is still unused once the lock is held.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

CACHE_DIR = "cli-job-cache"
USED_STAMP = "ar-used"  # Inside a cache: touched by each copy that used or built it (the idle clearing reads it).
COPY_CACHE_TOKENS = frozenset({"used", "built", "off", "fell_back_mount", "fell_back_busy", "fell_back_room",
                               "fell_back_build", "fell_back_fetch", "fell_back_clone", "fell_back_check",
                               "fell_back_error"})
FIRST_LOCK_WAIT_SECONDS = 30.0  # Only until this project's plain clone has been timed once on this machine.
_POLL_SECONDS = 0.1
# Fix 1 (point 1): what AR's git (cli_job_runner._git) raises: a failed git, its stall stop, its 600 s time limit
# (subprocess.TimeoutExpired), and the system's own errors.
_FAILED = (RuntimeError, OSError, ValueError, subprocess.SubprocessError)
_AR_NAME = re.compile(r"[0-9a-f]{16}\.(git|part)")  # Fix 1 (point 3): the only entries the clearing pass removes.


def cache_root_of(state_root) -> Path:
    """The caches' folder, derived from the installation's own state root (the portable-release rule)."""
    return Path(state_root) / CACHE_DIR


def _on_windows_drive(path: Path) -> bool:
    parts = Path(os.path.abspath(path)).parts
    return len(parts) >= 3 and parts[1] == "mnt" and len(parts[2]) == 1 and parts[2].isalpha()


def _key(project: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.abspath(project))).hexdigest()[:16]


def _remove(path: Path) -> None:
    """Remove what is at `path`: a real folder with its contents; a link or a file as itself (never a link's target)."""
    try:
        found = os.lstat(path)
    except OSError:
        return
    if stat.S_ISDIR(found.st_mode):
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            os.unlink(path)
        except OSError:
            pass


def _real_folder(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _own_root(root: Path) -> None:
    """The cache root as a real folder: a link or a file in its place is removed first (fix 1, point 2)."""
    if os.path.lexists(root) and not _real_folder(root):
        _remove(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not _real_folder(root):
        raise OSError("the job copy cache's folder is not a real folder")


def _facts_path(root: Path, key: str) -> Path:
    return root / (key + ".json")


def _read_facts(root: Path, key: str) -> dict:
    try:
        descriptor = os.open(_facts_path(root, key), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as facts_file:
            facts = json.loads(facts_file.read(65536).decode("utf-8"))
        return facts if isinstance(facts, dict) else {}
    except (OSError, ValueError):
        return {}


def note_plain_clone(root, project: Path, seconds: float) -> None:
    """A plain clone of this project took `seconds`: the longest a later copy waits for the cache's lock."""
    if root is None or _on_windows_drive(Path(root)):
        return
    try:
        root = Path(root)
        _own_root(root)
        key = _key(project)
        facts = _read_facts(root, key)
        facts["plain_clone_s"] = round(float(seconds), 3)
        part = _facts_path(root, key).with_suffix(".json.part")
        _remove(part)
        descriptor = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as facts_file:
            facts_file.write(json.dumps(facts))
        os.replace(part, _facts_path(root, key))  # A rename replaces a link in its place, never its target.
    except (OSError, ValueError):
        pass


def _lock_wait(root: Path, key: str) -> float:
    seconds = _read_facts(root, key).get("plain_clone_s")
    return float(seconds) if type(seconds) in (int, float) and seconds > 0 else FIRST_LOCK_WAIT_SECONDS


@contextmanager
def _locked(path: Path, wait: float | None):
    """Yields True with the lock held, or False when it was not free within `wait` seconds (None: try once). A lock
    file the clearing pass removed while this one waited on it is opened again, so two holders never overlap. A link
    in the lock's place is removed, never followed (fix 1, point 2)."""
    deadline = time.monotonic() + (wait or 0.0)
    while True:
        if os.path.islink(path):
            _remove(path)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if wait is None or time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(_POLL_SECONDS)
                continue
            try:
                same = os.fstat(descriptor).st_ino == os.lstat(path).st_ino
            except FileNotFoundError:
                same = False
            if not same:  # Removed (or replaced) under it: the finally below unlocks and closes it.
                if wait is None or time.monotonic() >= deadline:
                    yield False  # Never a spin: a lock file that keeps changing is a busy one.
                    return
                continue  # Open the current one.
            try:
                yield True
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            return
        finally:
            os.close(descriptor)


def _object_bytes(git, repository: Path) -> int:
    """What git's own count says the repository's objects take (loose, packed and garbage), in bytes."""
    counted = {}
    for line in git(repository, "count-objects", "-v").decode(errors="replace").splitlines():
        name, _, value = line.partition(":")
        if value.strip().isdigit():
            counted[name.strip()] = int(value.strip())
    return 1024 * sum(counted.get(name, 0) for name in ("size", "size-pack", "size-garbage"))


def _room_for(root: Path, need: int, copies: int) -> bool:
    """Room on the state disk for `copies` more of `need` bytes, read now (no fixed cap)."""
    return shutil.disk_usage(root).free >= copies * need


def _head(git, repository: Path) -> tuple[str, str, str]:
    """(commit, symbolic name or "HEAD" when detached, tree) of a repository's HEAD."""
    found = git(repository, "rev-parse", "HEAD^{commit}", "HEAD^{tree}", "--symbolic-full-name", "HEAD").decode().split()
    if len(found) != 3:
        raise ValueError("git did not name the repository's HEAD")
    commit, tree, name = found
    return commit, name, tree


def clone_via_cache(project: Path, copy: Path, root, *, git) -> str:
    """Clone `project` into `copy` through its cache; returns a COPY_CACHE_TOKENS token. On "used" or "built" the copy
    exists, is the project's HEAD (commit, branch, tree) and has no origin left; on any other token no copy exists and
    the caller makes today's clone. `git(cwd, *args)` is AR's own git (cli_job_runner._git)."""
    if root is None:
        return "off"
    root = Path(root)
    if _on_windows_drive(root):
        return "fell_back_mount"
    project, copy = Path(project).absolute(), Path(copy).absolute()
    _own_root(root)
    key = _key(project)
    cache, part = root / (key + ".git"), root / (key + ".part")
    with _locked(root / (key + ".lock"), _lock_wait(root, key)) as held:
        if not held:
            return "fell_back_busy"
        try:
            wanted = _head(git, project)
            # A link (or a file) in the cache's place is no cache: it is removed below (the link itself), and built anew.
            built = not _real_folder(cache) or not (cache / "HEAD").is_file()
            if not built and (cache / "shallow").is_file():
                # A normal fetch leaves shallow boundaries in place after the project is unshallowed.
                built = git(project, "rev-parse", "--is-shallow-repository").strip() == b"false"
        except _FAILED:
            return "fell_back_check"  # The project cannot provide the Git state needed for the cache.
        try:
            need = _object_bytes(git, project if built else cache)
        except _FAILED:
            need = None
        if need is None or not _room_for(root, need, 2):
            _remove(cache)
            return "fell_back_room"
        if built:
            _remove(cache)
            _remove(part)
            try:
                git(root, "clone", "-q", "--bare", "--no-hardlinks", "--", str(project), str(part))
                # Fix 2: only the project's heads and tags (and HEAD), as a warm cache's fetch takes: any other ref the
                # bare clone brought (notes, replace refs, anything else) goes before a copy is cloned from it.
                extra = [name for name in git(part, "for-each-ref", "--format=%(refname)").decode().split()
                         if not name.startswith(("refs/heads/", "refs/tags/"))]
                if extra:
                    git(part, "update-ref", "--stdin",
                        input_bytes="".join(f"delete {name}\n" for name in extra).encode())
                os.replace(part, cache)
            except _FAILED:
                _remove(part)
                return "fell_back_build"
        try:
            if not built:  # A cache just built holds the project's objects and refs already: no fetch.
                git(cache, "-c", "gc.autoDetach=false", "fetch", "-q", "--prune", "--", str(project),
                    "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*", "+HEAD:refs/ar-head")
            if wanted[1] == "HEAD":
                git(cache, "update-ref", "--no-deref", "HEAD", wanted[0])
            else:
                git(cache, "symbolic-ref", "HEAD", wanted[1])
            if _head(git, cache) != wanted:
                raise ValueError("the cache's HEAD is not the project's")
        except _FAILED:
            _remove(cache)
            return "fell_back_fetch"
        try:  # Fix 1 (point 5): the fetch may have grown it; room for one more copy of it now.
            after = _object_bytes(git, cache)
        except _FAILED:
            after = None
        if after is None or not _room_for(root, after, 1):
            _remove(cache)
            return "fell_back_room"
        try:
            git(copy.parent, "clone", "-q", "--no-hardlinks", "--", str(cache), str(copy))
        except _FAILED:
            _remove(copy)
            _remove(cache)
            return "fell_back_clone"
        try:
            git(copy, "remote", "remove", "origin")
            if _head(git, copy) != wanted:
                raise ValueError("the copy's HEAD is not the project's")
        except _FAILED:
            _remove(copy)
            _remove(cache)
            return "fell_back_check"
        try:
            (cache / USED_STAMP).touch()
        except OSError:
            pass
        return "built" if built else "used"


def _used_ns(path: Path) -> int:
    """When a cache was last used (its stamp); 0 for a half-built one or anything that is not a real cache folder."""
    if not _real_folder(path):
        return 0
    try:
        return os.lstat(path / USED_STAMP).st_mtime_ns
    except OSError:
        return 0


def clear_idle_caches(root, idle_ns: int, now_ns: int | None = None) -> int:
    """The idle clearing pass's part: remove each cache not used for `idle_ns` whose lock is free now and which is
    still unused once the lock is held, and any half-built one. Only names AR makes are removed. Returns how many
    caches went. A cache in use is left for the next pass."""
    if root is None or not _real_folder(Path(root)):
        return 0  # Nothing, or a link in the root's place: never followed (the next copy removes the link).
    root, now_ns = Path(root), time.time_ns() if now_ns is None else now_ns
    cleared = 0
    for entry in sorted(os.listdir(root)):
        if not _AR_NAME.fullmatch(entry):
            continue
        key = entry.rsplit(".", 1)[0]
        path = root / entry
        if entry.endswith(".git") and now_ns - _used_ns(path) < idle_ns:
            continue
        with _locked(root / (key + ".lock"), None) as held:
            if not held:
                continue
            if entry.endswith(".git") and now_ns - _used_ns(path) < idle_ns:
                continue  # Fix 1 (point 4): a copy used it between the first read and the lock.
            _remove(path)
            if entry.endswith(".git"):
                _remove(_facts_path(root, key))
                # Still held: a copy that opened this lock file waits here and then builds anew; one that opens it
                # after the unlink makes a new lock file, after this removal.
                _remove(root / (key + ".lock"))
                cleared += 1
    return cleared
