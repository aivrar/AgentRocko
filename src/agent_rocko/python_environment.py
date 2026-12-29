"""Baby step 8 (W4): one assembled Python environment per selection of groups, built from the one hashed lock.

An environment is a folder <root>/<selection>/ named by the hash of (lock identity, sorted groups):
  lib/           the packages, synced by uv from its cache with hard links (--require-hashes); lib/sitecustomize.py
  view/          links to the top-level folders and dist-info of AR's own installed distribution (from its RECORD)
  bin/python     runs group_launch.py for this environment; sys.executable names it inside
  claim          a file every process started in the environment holds a shared flock on (group_launch.py)
  receipt.json   written last: what was built and the folder's identity (group_launch.check compares them)
It is built in <selection>.building and renamed into place; a selection record (<root>/selected.json) names the one
in use, written with replace, like a release. Adding or removing a group is a new selection and a new folder; an old
folder is removed only when no claim holds it. Building, selecting and removing all happen under <root>/.build.lock.

The uv cache and the environments are on one filesystem (they share files by hard link) and move together; build()
refuses otherwise, and refuses a copy that was not linked. Standard library only (it runs in AR's server or as a
tool)."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import secrets
import select as select_module
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping, Sequence

try:
    from . import group_launch
except ImportError:  # Loaded by path as a tool (no package): its sibling is in the same folder.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import group_launch  # type: ignore[no-redef]

CORE_GROUP = "core"
EVERYDAY_GROUP = "everyday"
SELECTED = group_launch.SELECTED
BUILD_LOCK = ".build.lock"
REMOVING = ".removing-"
# M3: uv is judged by progress, not by a total time. Progress is a line of its output or a change in the bytes uv itself
# has read or written (/proc/<pid>/io rchar and wchar: network reads, cache reads and writes, its bytecode workers'
# answers; uv prints little without a terminal). Another program writing to the same disk is not uv's progress. Five
# minutes without either: the slowest silent step in proof 1 was 92 s of downloads; a dead link or a hung uv is not.
STALL_SECONDS = 300.0
PYTHON_IDENTITY_CODE = "import sys,sysconfig;print(sys.version.split()[0],sysconfig.get_platform())"
LINK_SAMPLE_FILES = 200  # M2: files looked at to see that uv linked rather than copied.
LOCK_POLL_SECONDS = 0.2  # F2: how often a wait for the build lock asks cancelled().
# F5: uv's summary lines, read as typed facts (a stage word and a number; never a name, path or address).
_UV_COUNTS = (("Resolved", "resolved", "packages"), ("Prepared", "prepared", "packages"),
              ("Installed", "installed", "packages"), ("Uninstalled", "uninstalled", "packages"),
              ("Audited", "audited", "packages"), ("Bytecode compiled", "compiled", "files"))
_SIZE_UNITS = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
SITECUSTOMIZE = '''"""AR Python environment (Baby step 8, W5). A child that finds this folder on PYTHONPATH runs site, which
loads this file. For the interpreter the environment was built for (not a venv, not another Python), it:
  1. takes the environment's claim first (a shared flock, for the life of this process; subprocess closes inherited
     descriptors by default, so a child cannot rely on its parent's) and confirms the path still names the file it
     holds; if it cannot, it prints one plain line and exits 70, as the wrapper does;
  2. puts the view and this folder after the standard library (the wrapped parent's order), processes this folder's
     .pth files, and takes the interpreter's own site-packages off sys.path, so a child sees what its wrapped parent
     sees and nothing the set lacks;
  3. sets sys.executable to the environment's bin/python, so its own children re-enter through the wrapper.
Any other interpreter that inherited PYTHONPATH steps aside quietly: the view and this folder are taken off sys.path
and nothing is claimed. Site ran the interpreter's own .pth lines before this file; that is the one window left."""
import os
import sys


def _ar_environment():
    import json
    lib = os.path.dirname(os.path.abspath(__file__))
    environment = os.path.dirname(lib)
    view = os.path.join(environment, "view")
    try:
        with open(os.path.join(environment, "receipt.json"), "rb") as stream:
            receipt = json.loads(stream.read(1 << 20))
        ours = (sys.prefix == sys.base_prefix and receipt.get("python_version") == sys.version.split()[0]
                and os.path.realpath(receipt.get("python") or "") == os.path.realpath(sys.executable))
    except (OSError, ValueError, AttributeError):
        ours = False
    if not ours:
        sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") not in (lib, view)]
        return
    try:
        import fcntl
        path = os.path.join(environment, "claim")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        held, now = os.fstat(descriptor), os.stat(path, follow_symlinks=False)
        if (held.st_dev, held.st_ino) != (now.st_dev, now.st_ino):
            raise OSError("replaced")
    except OSError:
        sys.stderr.write("This Python environment can't be used: it was removed or can't be claimed. Rebuild it from "
                         "the component page, or install the component again.\\n")
        sys.stderr.flush()
        os._exit(70)
    import site
    globals()["_claim"] = descriptor
    outside = set(site.getsitepackages()) | {site.getusersitepackages()}
    seen = set()
    rest = [p for p in sys.path if os.path.abspath(p or ".") not in (lib, view) and p not in outside
            and not (p in seen or seen.add(p))]
    standard = os.path.join(sys.base_prefix, "lib", "")
    after = max((i + 1 for i, p in enumerate(rest) if p.startswith(standard)), default=len(rest))
    sys.path[:] = rest[:after] + [view, lib] + rest[after:]
    site.addsitedir(lib)
    seen = set()
    sys.path[:] = [p for p in sys.path if not (p in seen or seen.add(p))]
    sys.executable = os.path.join(environment, "bin", "python")


_ar_environment()
del _ar_environment
'''
LAUNCHER = """#!/bin/sh
# AR Python environment: every start of this environment's Python goes through the wrapper (Baby step 8, W5).
exec {python} -I -S {launcher} {environment} "$@"
"""


class EnvironmentError_(RuntimeError):
    """A plain-words refusal (F9): its words may name a package and a count, never an absolute path or an address; its
    code is what AR's log carries (python_environment_use.SENTENCES gives each code its fixed sentence)."""

    def __init__(self, message: str, code: str = "failed") -> None:
        super().__init__(message)
        self.code = code


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def load_lock(path: Path) -> tuple[str, dict]:
    data = Path(path).read_bytes()
    lock = json.loads(data)
    if lock.get("schema") != 1 or not isinstance(lock.get("packages"), list) or not isinstance(lock.get("groups"), dict):
        raise EnvironmentError_("the Python set lock is not a schema 1 lock", "lock_invalid")
    return hashlib.sha256(data).hexdigest(), lock


def selection_name(lock_id: str, groups: Iterable[str]) -> str:
    return hashlib.sha256(_canonical({"lock": lock_id, "groups": sorted(set(groups))})).hexdigest()[:32]


def environment_groups(lock: Mapping[str, Any], groups: Iterable[str]) -> list[str]:
    chosen = {CORE_GROUP, *groups}
    if "python.service-core" in lock["groups"]:
        # Distinguish the new closure from a retained environment using the same set lock.
        chosen.add(EVERYDAY_GROUP)
    return sorted(chosen)


def selected_names(lock: Mapping[str, Any], groups: Iterable[str]) -> list[str]:
    chosen = set(environment_groups(lock, groups))
    everyday = EVERYDAY_GROUP in chosen and "python.service-core" in lock["groups"]
    if everyday:
        chosen.remove(EVERYDAY_GROUP)
        chosen.add("python.service-core")
    unknown = sorted(chosen - lock["groups"].keys())
    if unknown:
        raise EnvironmentError_("unknown Python groups: " + ", ".join(unknown), "groups_unknown")
    names = {name for group in chosen for name in lock["groups"][group]}
    if everyday:
        names.add("pillow")
    return sorted(names)


def render_requirements(lock: Mapping[str, Any], names: Sequence[str],
                        wheel_dir: Path | Mapping[str, Path] | None) -> str:
    """Exact, hashed lines for uv: index packages as name==version with every recorded hash; an AR-built wheel by its
    path, with its one hash, so an index file of the same version can never stand in for it. wheel_dir is one folder
    holding the wheels by file name, or a mapping of package name to the wheel file (the installation's stores)."""
    rows = {row["name"]: row for row in lock["packages"]}
    lines = []
    for name in names:
        row = rows[name]
        if "wheel" in row:
            if wheel_dir is None:
                raise EnvironmentError_(f"{name} is an AR-built wheel and no wheel folder was given", "wheel_missing")
            if isinstance(wheel_dir, Mapping):
                if name not in wheel_dir:
                    raise EnvironmentError_(f"{name} is an AR-built wheel and no file was given for it", "wheel_missing")
                path = Path(wheel_dir[name])
            else:
                path = Path(wheel_dir) / row["wheel"]
            lines.append(f"{path} --hash=sha256:{row['sha256']}")
        else:
            lines.append(f"{name}=={row['version']} " + " ".join(f"--hash=sha256:{value}" for value in row["hashes"]))
    return "\n".join(lines) + "\n"


def ar_view_entries(site_packages: Path, distribution: str = "agent-rocko") -> list[str]:
    """The top-level names AR's installed distribution records (packages, modules and its dist-info folder)."""
    for found in metadata.distributions(path=[str(site_packages)]):
        name = (found.metadata["Name"] or "").lower().replace("_", "-")
        if name != distribution:
            continue
        tops = set()
        for entry in found.files or ():
            parts = PurePosixPath(str(entry)).parts
            if parts and parts[0] not in {"..", "__pycache__"} and not parts[0].startswith("."):
                tops.add(parts[0])
        return sorted(tops)
    raise EnvironmentError_(f"AR's own distribution ({distribution}) is not installed", "ar_missing")


def python_identity(python: Path, run: Callable[..., Any] = subprocess.run) -> str:
    """M1: the interpreter as the lock names it (the same words compile_python_set_lock.py writes), e.g.
    '3.14.7 linux-x86_64'."""
    result = run([str(python), "-I", "-S", "-c", PYTHON_IDENTITY_CODE],
                 capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise EnvironmentError_("the image's Python could not be started", "python_unstartable")
    return result.stdout.strip()


def _fsync_dir(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_file(path: Path, data: bytes, mode: int = 0o644) -> None:
    temporary = path.with_name(path.name + ".part")
    with open(temporary, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, path)
    _fsync_dir(path.parent)


def _record_digest(lib: Path) -> tuple[str, int]:
    digest, count = hashlib.sha256(), 0
    for record in sorted(lib.glob("*.dist-info/RECORD")):
        digest.update(record.parent.name.encode() + b"\0" + hashlib.sha256(record.read_bytes()).digest())
        count += 1
    return digest.hexdigest(), count


def _linked_sample(lib: Path) -> dict:
    looked, linked = 0, 0
    for folder, _, names in os.walk(lib):
        for name in names:
            status = os.lstat(os.path.join(folder, name))
            if not name.endswith(".pyc") and os.path.basename(folder) != "__pycache__" and status.st_size:
                looked += 1
                linked += status.st_nlink > 1
            if looked >= LINK_SAMPLE_FILES:
                return {"looked": looked, "linked": linked}
    return {"looked": looked, "linked": linked}


def _same_filesystem(first: Path, second: Path) -> bool:
    return os.stat(first).st_dev == os.stat(second).st_dev


def uv_fact(line: str) -> dict:
    """F5: one line of uv's output as typed facts: a stage word from a fixed set, and a count or a size where uv states
    one. Never a package name, a path or an address, so a row a model reads can carry it."""
    text = line.strip()
    for head, stage, unit in _UV_COUNTS:
        found = re.match(rf"{head} (\d+) ", text)
        if found:
            return {"stage": stage, unit: int(found.group(1))}
    found = re.match(r"Downloading \S+ \(([\d.]+) ?([KMG]?)i?B\)", text)
    if found:
        return {"stage": "downloading", "bytes": int(float(found.group(1)) * _SIZE_UNITS[found.group(2)])}
    if text.startswith("Downloaded "):
        return {"stage": "downloaded"}
    if text.startswith(("+ ", "- ")):
        return {"stage": "added" if text[0] == "+" else "removed", "packages": 1}
    return {"stage": "working"}


def typed(fact: Mapping[str, Any]) -> dict:
    """F5: a progress fact without uv's raw line (the line is for uv.log and the install window only)."""
    return {key: value for key, value in fact.items() if key != "line"}


class _BuildLock:
    """The build lock, waited for without blocking (F2): while another build holds it, cancelled() is asked every
    LOCK_POLL_SECONDS and progress hears once that this one is waiting."""

    def __init__(self, root: Path, cancelled: Callable[[], bool] | None = None,
                 progress: Callable[[dict], None] | None = None, name: str = BUILD_LOCK,
                 waiting: str = "waiting for another build") -> None:
        self.root, self.cancelled, self.progress, self.name, self.waiting = root, cancelled, progress, name, waiting

    def __enter__(self) -> None:
        import fcntl
        self.descriptor = os.open(self.root / self.name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        told = False
        try:
            while True:
                try:
                    fcntl.flock(self.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    pass
                if not told and self.progress is not None:
                    told = True
                    self.progress({"stage": "waiting", "fact": self.waiting})
                if self.cancelled is not None and self.cancelled():
                    raise EnvironmentError_(f"the environment build was cancelled while {self.waiting}", "cancelled")
                time.sleep(LOCK_POLL_SECONDS)
        except BaseException:
            os.close(self.descriptor)
            raise

    def __exit__(self, *exc: Any) -> None:
        os.close(self.descriptor)


def _claim_alone(folder: Path) -> int | None:
    """An exclusive claim taken without waiting: the descriptor, or None when a process holds the environment. A
    missing claim file means nothing can hold it: a descriptor on nothing (-1)."""
    import fcntl
    try:
        descriptor = os.open(folder / group_launch.CLAIM, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return -1
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def _check_cancelled(cancelled: Callable[[], bool] | None, doing: str) -> None:
    """F18: a shutdown or an install's cancel reaches every long step after the sync, as it reaches the sync."""
    if cancelled is not None and cancelled():
        raise EnvironmentError_(f"the environment build was cancelled while {doing}", "cancelled")


def _rmtree(path: Path, cancelled: Callable[[], bool] | None = None) -> None:
    """shutil.rmtree that asks cancelled() once per folder (F18). What a cancel leaves (a .removing-* or a .building
    folder) is finished by the next build or collect under the build lock (C9)."""
    if cancelled is None:
        shutil.rmtree(path)
        return
    for folder, folders, names in os.walk(path, topdown=False):
        _check_cancelled(cancelled, "removing an environment")
        for name in names:
            os.unlink(os.path.join(folder, name))
        for name in folders:
            inner = os.path.join(folder, name)
            if os.path.islink(inner):
                os.unlink(inner)  # The view's links to AR's own folders: the link goes, never what it names.
            else:
                os.rmdir(inner)
    os.rmdir(path)


def _remove(root: Path, folder: Path, cancelled: Callable[[], bool] | None = None) -> dict:
    """Rename the folder aside, then remove it; a kill or a cancel (F18) in between leaves .removing-* for the next
    run under the lock (C9). Returns files, bytes given back (files with no other link) and seconds."""
    given_back, files = 0, 0
    for path, _, names in os.walk(folder):
        _check_cancelled(cancelled, "counting an environment's files")
        for item in names:
            status = os.lstat(os.path.join(path, item))
            files += 1
            if status.st_nlink == 1:
                given_back += status.st_blocks * 512
    gone = root / f"{REMOVING}{folder.name}-{secrets.token_hex(4)}"
    os.rename(folder, gone)
    _fsync_dir(root)
    started = time.monotonic()
    _rmtree(gone, cancelled)
    return {"environment": folder.name, "files": files, "bytes_given_back": given_back,
            "seconds": round(time.monotonic() - started, 3)}


def _finish_removals(root: Path, cancelled: Callable[[], bool] | None = None) -> None:
    for stale in root.iterdir():
        if stale.name.startswith(REMOVING) and stale.is_dir() and not stale.is_symlink():
            _rmtree(stale, cancelled)


def _wait_cancellable(command: list[str], cancelled: Callable[[], bool] | None, timeout: float) -> int:
    """F18: a short child (the start file's compile) waited for as the sync is: cancelled() is asked every half
    second, and a cancel or the time limit stops it."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                return process.wait(0.5)
            except subprocess.TimeoutExpired:
                pass
            _check_cancelled(cancelled, "compiling the start file")
            if time.monotonic() > deadline:
                raise EnvironmentError_("the environment's sitecustomize could not be compiled",
                                        "sitecustomize_failed")
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
        raise


def _process_bytes(pid: int) -> tuple[int, int] | None:
    """(rchar, wchar) of a running process: every byte it read or wrote, sockets and pipes included; None when the
    system does not say."""
    try:
        with open(f"/proc/{pid}/io", "rb") as stream:
            fields = dict(line.split(b":", 1) for line in stream.read().splitlines() if b":" in line)
        return int(fields[b"rchar"]), int(fields[b"wchar"])
    except (OSError, KeyError, ValueError):
        return None


def _run_uv(command: list[str], env: Mapping[str, str], log_path: Path, *,
            progress: Callable[[dict], None] | None, cancelled: Callable[[], bool] | None,
            stall_seconds: float, clock: Callable[[], float]) -> int:
    """M3: uv's output goes to uv.log as it comes and line by line to progress (F5: the raw line under "line", for the
    install window, and typed facts beside it); cancelled() stops it; it is stopped when it shows no progress for
    stall_seconds (no total time limit)."""
    started = clock()
    with open(log_path, "wb") as log:
        process = subprocess.Popen(command, env=dict(env), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, start_new_session=True)
        stream = process.stdout.fileno()
        last, moved, pending = clock(), _process_bytes(process.pid), b""
        try:
            while True:
                ready, _, _ = select_module.select([stream], [], [], 0.5)
                if ready:
                    data = os.read(stream, 65536)
                    if data:
                        log.write(data)
                        log.flush()
                        last = clock()
                        pending += data
                        *lines, pending = pending.split(b"\n")
                        for line in lines:
                            if progress is not None and line.strip():
                                text = line.decode("utf-8", "replace").strip()
                                progress({"line": text, **uv_fact(text), "seconds": round(clock() - started, 1)})
                    else:
                        try:
                            return process.wait(timeout=0.5)
                        except subprocess.TimeoutExpired:
                            pass
                if cancelled is not None and cancelled():
                    raise EnvironmentError_("the environment build was cancelled", "cancelled")
                now_moved = _process_bytes(process.pid)
                if now_moved != moved:
                    moved, last = now_moved, clock()
                if clock() - last > stall_seconds:
                    raise EnvironmentError_(f"uv made no progress for {int(stall_seconds // 60)} minutes and was "
                                            "stopped; see uv.log", "uv_stalled")
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        finally:
            process.stdout.close()


def build(root: Path, lock_path: Path, groups: Iterable[str], *, uv: Path, python: Path,
          wheel_dir: Path | Mapping[str, Path] | None,
          ar_site_packages: Path, cache_dir: Path, launcher: Path | None = None,
          index_url: str = "https://pypi.org/simple", environ: Mapping[str, str] | None = None,
          progress: Callable[[dict], None] | None = None, cancelled: Callable[[], bool] | None = None,
          select: bool = False, stall_seconds: float = STALL_SECONDS,
          run: Callable[..., Any] = subprocess.run, clock: Callable[[], float] = time.monotonic,
          replace: bool = False) -> dict:
    """Build (or find) the environment for these groups, and with select=True make it the one in use under the same
    lock (C2). cache_dir is uv's cache, from the installation, on the same filesystem as root (M2). Returns its receipt
    plus "reused" and "seconds". replace=True (a repair after a failed full check): an existing folder is not reused
    even when its identity check passes; it takes the damaged-folder path (claimed alone, removed, built again)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    if not _same_filesystem(cache_dir, root):
        raise EnvironmentError_("uv's cache and the Python environments must be on one disk (they share files by hard "
                                "link); move them together", "cache_other_disk")
    launcher = Path(launcher or group_launch.__file__).resolve()
    lock_id, lock = load_lock(lock_path)
    found = python_identity(python, run)
    if found != lock.get("python"):
        raise EnvironmentError_(f"the Python set lock is for Python {lock.get('python')}, but the image's Python is "
                                f"{found}", "python_mismatch")
    chosen = environment_groups(lock, groups)
    name = selection_name(lock_id, chosen)
    final, building = root / name, root / f"{name}.building"
    started = clock()
    with _BuildLock(root, cancelled, progress):
        _finish_removals(root, cancelled)
        if final.is_dir():
            try:
                if replace:  # Its bytes failed the full check: the cheap check passing proves nothing here.
                    raise group_launch.Unusable("its files failed the full check")
                receipt = group_launch.check(final)
            except group_launch.Unusable as problem:
                receipt = None if replace else _record_only_stale(root, final)
                if receipt is not None:  # F4: a kill between the rename and the record; the folder itself is good.
                    if select or _selected_or_none(root) is not None:  # F11: an unreadable one only when selecting.
                        _select_locked(root, name)
                        return {**receipt, "reused": True, "reselected": True, "seconds": round(clock() - started, 3)}
                    return {**receipt, "reused": True, "seconds": round(clock() - started, 3)}
                holder = _claim_alone(final)  # C3: a broken environment is rebuilt when nothing uses it.
                if holder is None:
                    raise EnvironmentError_(f"the Python environment {name} is damaged ({problem}) and in use; it is "
                                            "rebuilt once the programs using it have stopped", "in_use") from None
                try:
                    _remove(root, final, cancelled)
                finally:
                    if holder >= 0:
                        os.close(holder)
            else:
                if select:
                    _select_locked(root, name)
                return {**receipt, "reused": True, "seconds": round(clock() - started, 3)}
        if building.exists():
            _rmtree(building, cancelled)  # A build that died: under the build lock nothing else writes it.
        building.mkdir()
        lib = building / "lib"
        requirements = building / "requirements.txt"
        _write_file(requirements, render_requirements(lock, selected_names(lock, chosen), wheel_dir).encode())
        command = [str(uv), "pip", "sync", "--require-hashes", "--no-config", "--target", str(lib), "--python",
                   str(python), "--link-mode", "hardlink", "--compile-bytecode", "--index-url", index_url,
                   str(requirements)]
        # F3: no inherited UV_* or PIP_* setting reaches uv (--no-config then means what it says); the cache is ours.
        env = {key: value for key, value in (os.environ if environ is None else environ).items()
               if not key.startswith(("UV_", "PIP_"))}
        env["UV_CACHE_DIR"] = str(cache_dir)
        if progress is not None:
            progress({"stage": "syncing", "seconds": round(clock() - started, 1)})
        sync_started = clock()
        code = _run_uv(command, env, building / "uv.log", progress=progress, cancelled=cancelled,
                       stall_seconds=stall_seconds, clock=clock)
        sync_seconds = round(clock() - sync_started, 3)
        if code != 0:
            raise EnvironmentError_(f"uv could not sync the environment (exit {code}); see uv.log", "uv_failed")
        linked = _linked_sample(lib)
        if linked["looked"] and not linked["linked"]:
            raise EnvironmentError_("uv copied the packages instead of linking them to its cache; the environment "
                                    "would take its full size again. Put uv's cache on the environments' disk",
                                    "uv_copied")
        _write_file(lib / "sitecustomize.py", SITECUSTOMIZE.encode())
        compiled = _wait_cancellable([str(python), "-I", "-S", "-c", "import py_compile, sys; py_compile.compile("
                                      "sys.argv[1], doraise=True)", str(lib / "sitecustomize.py")], cancelled, 120)
        if compiled != 0:
            raise EnvironmentError_("the environment's sitecustomize could not be compiled", "sitecustomize_failed")
        (building / "bin").mkdir()
        _write_file(building / "bin" / "python", LAUNCHER.format(
            python=shlex.quote(str(python)), launcher=shlex.quote(str(launcher)),
            environment=shlex.quote(str(final))).encode(), mode=0o755)
        view = building / "view"
        view.mkdir()
        entries = ar_view_entries(Path(ar_site_packages))
        for entry in entries:
            target = Path(ar_site_packages) / entry
            if target.exists():
                os.symlink(target, view / entry)
        (building / group_launch.CLAIM).touch()
        digest, records = _record_digest(lib)
        if progress is not None:
            progress({"stage": "checking", "seconds": round(clock() - started, 1)})
        check_started = clock()
        checked = full_check(building, expected=(digest, records),  # C10: once at build, before the rename.
                             exceptions=lock_record_exceptions(lock), cancelled=cancelled)
        if checked["problems"]:
            raise EnvironmentError_(f"the synced environment does not match its RECORD files ("
                                    f"{len(checked['problems'])} files differ)", "record_mismatch")
        files = 0
        for _, _, names in os.walk(lib):
            _check_cancelled(cancelled, "counting the environment's files")
            files += len(names)
        receipt = {"schema": group_launch.RECEIPT_SCHEMA, "complete": True, "environment": name, "lock": lock_id,
                   "groups": chosen, "python": str(python), "python_version": found.split()[0],
                   "launcher": str(launcher), "view": entries, "record_digest": digest, "distributions": records,
                   "files": files, "linked_sample": linked, "sync_seconds": sync_seconds,
                   "full_check_seconds": round(clock() - check_started, 3), "built_at_ns": time.time_ns(),
                   "shared_files": checked.get("shared", {}),
                   "unhashed_files": checked.get("unhashed", 0),  # F22: RECORD rows with no hash (a number).
                   # F16: the lock's RECORD exceptions this environment used; later full checks judge against these.
                   **({"record_exceptions": checked["record_exceptions"]} if checked.get("record_exceptions") else {}),
                   "identity": group_launch.identity(building)}  # The rename keeps every inode and name it binds.
        _write_file(building / group_launch.RECEIPT, _canonical(receipt))
        _fsync_dir(building)
        _check_cancelled(cancelled, "finishing the environment")  # The last point before it becomes the new one.
        os.rename(building, final)
        _fsync_dir(root)
        receipt = group_launch.check(final, use_record=False)
        if select or (_selected_or_none(root) or {}).get("environment") == name:
            _select_locked(root, name)  # C3: a rebuilt selected environment's record follows its new receipt.
    return {**receipt, "reused": False, "seconds": round(clock() - started, 3)}


def _record_only_stale(root: Path, final: Path) -> dict | None:
    """F4: the receipt when the selection record names this folder and only the record disagrees with it, or (F11) when
    the record can't be read, so it is no selection; in both the folder passes its identity check against its own
    receipt. Otherwise None, and the folder is treated as damaged."""
    if _selected_or_none(root) is not None and selected(root).get("environment") != final.name:
        return None
    try:
        return group_launch.check(final, use_record=False)
    except group_launch.Unusable:
        return None


def _select_locked(root: Path, name: str) -> dict:
    receipt = group_launch.check(Path(root) / name, use_record=False)
    record = {"environment": name, "lock": receipt["lock"], "groups": receipt["groups"],
              "receipt_sha256": hashlib.sha256((Path(root) / name / group_launch.RECEIPT).read_bytes()).hexdigest()}
    _write_file(Path(root) / SELECTED, _canonical(record))
    return record


def select(root: Path, name: str, *, cancelled: Callable[[], bool] | None = None,
           progress: Callable[[dict], None] | None = None) -> dict:
    """Make this environment the one in use: the selection record, written with replace, under the build lock."""
    with _BuildLock(Path(root), cancelled, progress):
        return _select_locked(Path(root), name)


def selected(root: Path) -> dict | None:
    path = Path(root) / SELECTED
    if path.is_symlink():
        raise ValueError("Python environment selection must be a regular file")
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    name = record.get("environment") if isinstance(record, dict) else None
    if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{32}", name):
        raise ValueError("Python environment selection names no valid folder")
    if "groups" in record and (not isinstance(record["groups"], list)
                               or any(not isinstance(group, str) for group in record["groups"])):
        raise ValueError("Python environment selection names no valid groups")
    return record


def _selected_or_none(root: Path) -> dict | None:
    """F11: for the builder an unreadable selection record is no selection; a select rewrites it. (collect() still
    refuses on one: it must never take the selected environment for an unselected one.)"""
    try:
        record = selected(root)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def collect(root: Path, *, cancelled: Callable[[], bool] | None = None,
            progress: Callable[[dict], None] | None = None, spare: Iterable[str] = ()) -> list[dict]:
    """Remove every environment that is not selected and that no process holds a claim on, and finish removals a kill
    interrupted (C9). The selection is read under the build lock (C2). Returns what went, with the bytes given back
    (files with no other link; hard links into uv's cache give back nothing until the cache entry goes too). spare
    (F19): environments left for the next round (the one an activation just replaced: a launch that checked it may not
    have taken its claim yet). cancelled() is asked per folder and during each removal (F18)."""
    root = Path(root)
    removed = []
    spared = set(spare)
    with _BuildLock(root, cancelled, progress):
        keep = (selected(root) or {}).get("environment")
        _finish_removals(root, cancelled)
        for folder in sorted(root.iterdir()):
            _check_cancelled(cancelled, "removing environments nothing uses")
            if (not folder.is_dir() or folder.is_symlink() or folder.name == keep or folder.name in spared
                    or "." in folder.name):
                continue
            if not (folder / group_launch.CLAIM).exists():
                continue  # Not an environment.
            holder = _claim_alone(folder)
            if holder is None:
                continue  # In use.
            try:
                removed.append(_remove(root, folder, cancelled))
            finally:
                if holder >= 0:
                    os.close(holder)
        for stale in root.glob("*.building"):
            _rmtree(stale, cancelled)  # Under the build lock: a build that died.
    return removed


# F22: the RECORD hash algorithms checked: the standard library's fixed-length ones.
_RECORD_ALGORITHMS = frozenset(hashlib.algorithms_guaranteed) - {"shake_128", "shake_256"}


def _distribution_name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def lock_record_exceptions(lock: Mapping[str, Any]) -> dict:
    """F16: the lock's per-package RECORD exceptions (a pinned wheel whose own RECORD names other bytes than it ships;
    the compile tool writes each entry only after comparing the installed bytes with the wheel's): distribution name
    -> {"version", "files": {relative path: sha256 hex of the wheel's real bytes}}."""
    return {_distribution_name(row["name"]): {"version": row.get("version"), "files": dict(row["record_exceptions"])}
            for row in lock.get("packages", ()) if row.get("record_exceptions")}


def full_check(environment: Path, expected: tuple[str, int] | None = None,
               exceptions: Mapping[str, Mapping[str, Any]] | None = None,
               cancelled: Callable[[], bool] | None = None) -> dict:
    """The full rehash: every file each distribution's RECORD lists, against its recorded hash; and the set of RECORD
    files against the receipt's digest and distribution count (C10), so a file changed together with its RECORD line
    is found. A file whose bytes are none of its RECORD lines' passes only when an exception names that path for an owner
    of that version and the bytes have exactly the exception's sha256 (F16): at build the exceptions come from the lock,
    afterwards from the receipt, which keeps the ones the build used (returned under "record_exceptions"). A file two distributions both ship (proof: flashinfer-python and torch-c-dlpack-ext each ship a top-level
    build_backend.py; uv lets the last one win without a word) passes when its bytes are one of the claimed versions,
    and is reported under "shared": its owners, which owners' bytes are present, and whether the owners agree. What stays unproven: .pyc files (RECORD lists no hash for them;
    Python checks them against their source only by time and size), and a file changed through its hard link in uv's
    cache, which is the same file and changes every environment that links it. F22: a RECORD row hashed with another
    algorithm the standard library has is checked with that algorithm (one with an algorithm it lacks counts as
    unhashed); a row with no hash that is not its distribution's own RECORD file or a .pyc is counted under "unhashed"
    (a number, no refusal). F18: cancelled() is asked once per file and per megabyte read."""
    environment = Path(environment)
    lib = environment / "lib"
    if expected is None:
        receipt = json.loads((environment / group_launch.RECEIPT).read_bytes())
        expected = (receipt.get("record_digest"), receipt.get("distributions"))
        if exceptions is None:
            exceptions = receipt.get("record_exceptions") or {}
    exceptions = exceptions or {}
    used: dict[str, dict] = {}
    problems = []
    if _record_digest(lib) != tuple(expected):
        problems.append("the set of RECORD files differs from the receipt")
    claims: dict[str, list[tuple[str, str, str]]] = {}  # path -> (algorithm, recorded value, owner)
    unhashed = 0
    for record in sorted(lib.glob("*.dist-info/RECORD")):
        _check_cancelled(cancelled, "checking the environment's files")
        own = f"{record.parent.name}/RECORD"
        # RECORD is CSV (a name with a comma is quoted, as vllm's fused_moe configs are): read it as CSV.
        for parts in csv.reader(io.StringIO(record.read_text(encoding="utf-8"))):
            if len(parts) != 3 or not parts[0]:
                continue
            algorithm, _, value = parts[1].partition("=")
            if value and algorithm in _RECORD_ALGORITHMS:
                claims.setdefault(parts[0], []).append((algorithm, value, record.parent.name))
            elif parts[0] != own and not parts[0].endswith(".pyc"):
                unhashed += 1
    checked = sum(len(owners) for owners in claims.values())
    shared = {}
    lib_resolved = lib.resolve()
    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    for relative, owners in claims.items():
        _check_cancelled(cancelled, "checking the environment's files")
        if (
            not isinstance(relative, str)
            or not relative
            or "\x00" in relative
            or "\\" in relative
        ):
            problems.append(relative)
            continue
        posix_rel = PurePosixPath(relative)
        if (
            posix_rel.is_absolute()
            or not posix_rel.parts
            or any(part in {"", ".", ".."} for part in posix_rel.parts)
            or posix_rel.parts[0].endswith(":")
        ):
            problems.append(relative)
            continue
        target = lib_resolved
        symlink_hit = False
        for part in posix_rel.parts:
            target = target / part
            try:
                if target.is_symlink():
                    symlink_hit = True
                    break
            except OSError:
                symlink_hit = True
                break
        if symlink_hit:
            problems.append(relative)
            continue
        resolved_target = target.resolve(strict=False)
        if resolved_target == lib_resolved or not resolved_target.is_relative_to(lib_resolved):
            problems.append(relative)
            continue
        digests = {algorithm: hashlib.new(algorithm) for algorithm in {"sha256", *(a for a, _, _ in owners)}}
        try:
            fd = os.open(target, open_flags)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    problems.append(relative)
                    continue
                with os.fdopen(fd, "rb") as stream:
                    fd = -1
                    while chunk := stream.read(1 << 20):
                        _check_cancelled(cancelled, "checking the environment's files")
                        for each in digests.values():
                            each.update(chunk)
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError:
            problems.append(relative)
            continue
        digest = digests["sha256"]
        matching = {owner for algorithm, value, owner in owners
                    if base64.urlsafe_b64encode(digests[algorithm].digest()).rstrip(b"=").decode() == value}
        if not matching:
            for _, _, owner in owners:
                name, _, version = owner.removesuffix(".dist-info").rpartition("-")
                entry = exceptions.get(_distribution_name(name)) or {}
                if entry.get("version") == version and (entry.get("files") or {}).get(relative) == digest.hexdigest():
                    used.setdefault(_distribution_name(name), {"version": version, "files": {}})["files"][relative] = (
                        digest.hexdigest())
                    break
            else:
                problems.append(relative)
        if len(owners) > 1:
            shared[relative] = {"owners": sorted(owner for _, _, owner in owners), "present": sorted(matching),
                                "agree": len({(algorithm, value) for algorithm, value, _ in owners}) == 1}
    shared = dict(sorted(shared.items()))
    return {"checked": checked, "problems": problems, **({"shared": shared} if shared else {}),
            **({"record_exceptions": used} if used else {}), **({"unhashed": unhashed} if unhashed else {})}
