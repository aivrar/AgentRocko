"""Trusted sandbox entrypoint: inspect/run a project, then replace this process.

Source258: a host generate step (ROCKO_KEEP_FD set) instead runs the command as a child, stops every other process in
the sandbox once it exits, and sends the declared keep paths back over that pipe as base64. The host checks them again
and writes them like an edit; nothing else the command wrote leaves the sandbox.

Invoked only inside the existing unshared/cgroup-limited qualification sandbox.
The durable workspace is mounted read-only at /source. This entry copies it to
/candidate, a size-limited tmpfs, so tests and builds can write beside the source.
Those changes go with the sandbox. No generated files or command output are
accepted as host instructions.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time

# The same bounds the host checks (self_build_behavioral_qualification); this file runs alone in the sandbox.
MAX_KEPT_FILE_BYTES = 32768  # One workspace file write, which is how the host stores each kept file.
MAX_KEPT_BYTES = 128 * 1024


def _alive_others():
    """Every live process in this sandbox's pid namespace but its init (1) and this entry."""
    me, found = os.getpid(), []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in (1, me):
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as stream:
                state = stream.read().rsplit(b")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        if state not in (b"Z", b"X"):
            found.append(int(name))
    return found


def _stop_others():
    """Nothing the command left running may change a kept file while it is read."""
    for _ in range(100):
        alive = _alive_others()
        if not alive:
            return True
        for pid in alive:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0] > 0:
                pass
        except ChildProcessError:
            pass
        time.sleep(0.02)
    return not _alive_others()


def _too_big(path, size):
    return f"kept file {path} is {size} bytes; each kept file is at most {MAX_KEPT_FILE_BYTES} bytes of UTF-8 text"


def _kept(paths):
    """The keep paths' bytes as base64, or a typed refusal naming the file, its size and the bound. Never cut short."""
    files, total = {}, 0
    for path in paths:
        full = os.path.join("/candidate", path)
        try:
            info = os.lstat(full)
        except FileNotFoundError:
            # Source314a: say what to do next. The start of the sentence is matched by the host (stage_config_failed).
            return None, (f"the generate step did not write {path}; it must write every keep path. What the command "
                          "prints is not saved: have the command itself create the file in the copy")
        if os.path.realpath(full) != full or not stat.S_ISREG(info.st_mode):
            return None, f"{path} is not a regular file in the project, so it cannot be kept"
        if info.st_size > MAX_KEPT_FILE_BYTES:
            return None, _too_big(path, info.st_size)
        with os.fdopen(os.open(full, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            data = stream.read(MAX_KEPT_FILE_BYTES + 1)
        if len(data) > MAX_KEPT_FILE_BYTES:
            return None, _too_big(path, len(data))
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None, f"kept file {path} is not UTF-8 text; only text files can be kept"
        total += len(data)
        if total > MAX_KEPT_BYTES:
            return None, (f"kept files reach {total} bytes at {path} ({len(data)} bytes); together they are at most "
                          f"{MAX_KEPT_BYTES} bytes")
        files[path] = base64.b64encode(data).decode("ascii")
    return files, None


def _generate(command, keep_fd, keep):
    """Source258: run the command as a child, then send back exactly the keep paths, or why they can't be kept."""
    child = subprocess.Popen(command, start_new_session=True)
    returncode = child.wait()
    if returncode != 0:
        reply = {"files": None}
    elif not _stop_others():
        reply = {"refused": "processes the generate step started could not be stopped"}
    else:
        files, refusal = _kept(json.loads(keep))
        reply = {"files": files} if refusal is None else {"refused": refusal}
    view = memoryview(json.dumps(reply, separators=(",", ":")).encode("ascii"))
    while view:
        view = view[os.write(keep_fd, view):]
    os.close(keep_fd)
    return returncode if returncode >= 0 else 128 - returncode


def _node_executable() -> str:
    pinned = "/usr/local/lib/agent-rocko/javascript/v24.21.0/node"
    if os.path.isfile(pinned) and os.access(pinned, os.X_OK):
        return pinned
    found = shutil.which("node")
    if found is None:
        raise FileNotFoundError("Node runtime is unavailable in the sandbox")
    return found


def main():
    runtime, *arguments, python = sys.argv[1:]
    if runtime not in {"python", "bash", "node"}:
        raise ValueError("Unsupported workspace runtime")
    keep_fd, keep = os.environ.pop("ROCKO_KEEP_FD", None), os.environ.pop("ROCKO_KEEP", None)
    # The same names the scan leaves out, so the copy is no larger than the scan's bound.
    copied = int(os.environ.pop("ROCKO_COPY_FD"))
    shutil.copytree("/source", "/candidate", symlinks=True, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".git", ".recovery", "__pycache__"))
    os.write(copied, b"1")
    os.close(copied)
    os.chdir("/candidate")
    if runtime == "python":
        executable = python
    elif runtime == "bash":
        executable = "/usr/bin/bash"
    else:
        executable = _node_executable()
    command = [executable, *(["-B"] if runtime == "python" else []), *arguments]
    if keep_fd is not None:
        raise SystemExit(_generate(command, int(keep_fd), keep))
    os.execv(executable, command)


if __name__ == "__main__":
    main()
