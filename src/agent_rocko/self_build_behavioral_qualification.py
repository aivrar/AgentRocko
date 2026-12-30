"""Host-owned, Linux-only sandbox launcher for bounded harness regressions."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid

MAX_LOG_BYTES = 1024 * 1024
MAX_WORKSPACE_LOG_BYTES = 16 * 1024 * 1024
MAX_WORKSPACE_SECONDS = 1800
# Wave12: 147 candidate test files (~1,100 tests) outgrew the old 90 s. The candidate run's wall clock and each
# process's RLIMIT_CPU share this bound; production's check-harness-behavior timeout stays above it.
QUALIFICATION_SECONDS = 240
BASELINE_SECONDS = 90  # A baseline runs at most 32 named tests, inside self_build_baseline's 120 s.
WORKSPACE_PIDS = 512
# Source254: the last folder holds a `python` link to the sandbox's interpreter, for images that ship only python3.
WORKSPACE_ALIAS_DIR = "/run/agent-rocko/bin"
WORKSPACE_PATH = "/usr/bin:/usr/local/bin:/usr/local/lib/agent-rocko/javascript/v24.21.0:" + WORKSPACE_ALIAS_DIR
EXPECTED_HOST_TESTS = 6
PREFIX = "ROCKO_BEHAVIOR_RESULT="


def changed_candidate_tests(candidate):
    """Source164: candidate self_build_tests files that are new or differ from the installed ones (at most 32).

    The installed tree is the candidate's base. These run alone, so they can't patch what the unchanged tests check.
    """
    root = Path(candidate) / "src/agent_rocko/self_build_tests"
    installed = Path(__file__).resolve().with_name("self_build_tests")
    if root.is_symlink() or not root.is_dir():
        return []  # The sandboxed loader refuses this itself.
    names = []
    for path in sorted(root.glob("test_*.py"))[:1024]:
        if path.is_symlink() or not path.is_file() or not path.stem.isidentifier():
            continue  # The sandboxed loader refuses these itself.
        mine = installed / path.name
        if mine.is_symlink() or not mine.is_file() or mine.read_bytes() != path.read_bytes():
            names.append(path.name)
    return names  # More than 32 fails closed in the sandbox runner ("split the change").


def _failure_lines(output, limit=64, max_bytes=4096):
    """The whole log's test failure lines, each once, in order: headers, error lines and totals. Only the log's last
    12,000 characters are kept, and a test that prints a lot can push every failure out of them. At most 64 lines and
    4 KB, so a model reading the result isn't given much more than before."""
    import re
    pattern = re.compile(r'^(?:FAIL|ERROR|FAILED)\b.*$|^\w*(?:Error|Exception)\b.*$|^Ran \d+ tests?\b.*$', re.M)
    lines, size = [], 0
    for match in pattern.finditer(output):
        line = match.group(0).strip()[:200]
        if line not in lines:
            size += len(line.encode('utf-8')) + 1
            if len(lines) >= limit or size > max_bytes:
                break
            lines.append(line)
    return lines


def _completion(output, *, baseline=False, alone=()):
    """Validate reported completion separately from whether the tests passed.

    Source166: a regression result names the tests it ran alone; they must be exactly `alone`, the names the host passed.
    """
    prefix = 'ROCKO_BASELINE_RESULT=' if baseline else PREFIX
    records = [line[len(prefix):] for line in output.splitlines() if line.startswith(prefix)]
    if len(records) != 1 or len(records[0]) > 8192:
        return None
    try:
        child = json.loads(records[0])
    except (ValueError, RecursionError):
        return None
    fields = ({"schema_version", "baseline", "outcome"} if baseline
              else {"schema_version", "host", "candidate", "alone", "alone_seconds_used", "outcome"})
    if not isinstance(child, dict) or set(child) != fields:
        return None
    if not baseline:
        used = child["alone_seconds_used"]
        if type(used) not in (int, float) or not 0 <= used <= 3600:
            return None
        rows = child["alone"]
        if (not isinstance(rows, list)
                or any(not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str)
                       or not (row[1] is None or (type(row[1]) is int and row[1] >= 0)) for row in rows)
                or [row[0] for row in rows] != list(alone)):
            return None
        if any(row[1] is None or row[1] == 0 for row in rows) and isinstance(child.get("candidate"), dict) \
                and child["candidate"].get("errors") == 0:
            return None
    if type(child['schema_version']) is not int or child['schema_version'] != 1:
        return None
    groups = (("baseline", 1),) if baseline else (("host", EXPECTED_HOST_TESTS), ("candidate", 1))
    count_fields = {"tests", "failures", "errors", "skipped", "unexpected_successes", "expected_failures"}
    for name, minimum in groups:
        counts = child[name]
        if (not isinstance(counts, dict) or set(counts) != count_fields
                or any(type(value) is not int or value < 0 for value in counts.values())
                or counts['tests'] < minimum):
            return None
    if baseline:
        counts = child['baseline']
        clean = all(counts[key] == 0 for key in counts if key not in {'tests', 'failures'})
        expected = ('regression_reproduced' if counts['failures'] else 'not_reproduced') if clean else 'invalid'
    else:
        clean = all(child[name][key] == 0 for name, _ in groups for key in count_fields - {'tests'})
        expected = 'passed' if clean else 'failed'
    return child if child['outcome'] == expected else None


# 16 tasks stalled node's threads in the packaged JavaScript tests until their timeouts, so every candidate failed.
# 24 was the least that passed (`p130_qualify_limits.py`); 64 left room for hosts with more CPUs (Source130).
# Burst3 / Wave31: 160+ candidate test modules (~1,440 tests) run sharded across up to 4 workers inside this cgroup;
# 1 GiB / 256 PIDs / 4.0 CPU cores keep aggregate containment strict while accommodating Node/fabric test threads.
AGGREGATE_LIMITS = {"memory_bytes": 1024 * 1024 * 1024, "pids": 256, "cpu_quota_us": 400000, "cpu_period_us": 100000}


def workspace_limits(cpu_millicores=500, memory_bytes=384 * 1024 * 1024):
    """A project run's box, sized by what the broker granted. The cgroup is the safety line."""
    if (type(cpu_millicores) is not int or type(memory_bytes) is not int
            or not 100 <= cpu_millicores <= 1024 * 1000 or not 128 * 1024 ** 2 <= memory_bytes <= 2 ** 44):
        raise ValueError("Workspace limits are outside their bound")
    return {"memory_bytes": memory_bytes, "pids": WORKSPACE_PIDS,
            "cpu_quota_us": cpu_millicores * 100, "cpu_period_us": 100000}


def _read_control(path):
    with path.open("r", encoding="ascii") as handle:
        value = handle.read(65537)
    if len(value) > 65536:
        raise RuntimeError("cgroup control exceeds read bound")
    return value.strip()


def _set_control(path, value):
    value = str(value)
    with path.open("w", encoding="ascii") as handle:
        handle.write(value + "\n")
    if _read_control(path).split() != value.split():
        raise RuntimeError("cgroup limit readback differs: " + path.name)


def _cgroup_mounts():
    with open("/proc/self/mountinfo", encoding="ascii") as handle:
        content = handle.read(262145)
    if len(content) > 262144:
        raise RuntimeError("mount inventory exceeds bound")
    mounts = {}
    for line in content.splitlines():
        left, separator, right = line.partition(" - ")
        if not separator:
            raise RuntimeError("invalid mount inventory")
        fields, details = left.split(), right.split()
        if len(fields) < 6 or len(details) < 3:
            raise RuntimeError("invalid mount inventory")
        if details[0] not in {"cgroup", "cgroup2"}:
            continue
        # Only existing root mounts at these fixed locations are eligible.
        if fields[3] != "/" or "\\" in fields[4]:
            continue
        path = Path(fields[4])
        if path != Path("/sys/fs/cgroup") and path.parent != Path("/sys/fs/cgroup"):
            continue
        if path.is_symlink():
            continue
        mounts[path] = (details[0], set(details[2].split(",")))
    return mounts


# Source306 (item 5, auditor 110500): a workspace command (the host test or generate step) is watched live, as JobWatch
# watches a CLI's tools: its output bytes, and the CPU time and I/O of every process in its cgroup. Nothing moving for
# PROGRESS_QUIET_SECONDS is clear trouble (a hang, a deadlock, a wait that never ends), so the run stops then rather
# than at its own timeout (up to 1800 s). A busy loop still uses CPU, so its timeout stays its backstop.
PROGRESS_QUIET_SECONDS = 120.0
PROGRESS_SAMPLE_SECONDS = 2.0


def _proc_usage(pid):
    """CPU ticks and read+write characters of one process, or None when it is gone or unreadable."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        ticks = int(fields[11]) + int(fields[12])
        io = sum(int(line.split()[1]) for line in Path(f"/proc/{pid}/io").read_text().splitlines()
                 if line.startswith(("rchar:", "wchar:")))
        return ticks, io
    except (OSError, ValueError, IndexError):
        return None


class _RunProgress:
    """Source306: samples the run every PROGRESS_SAMPLE_SECONDS; `sample` returns a stop reason, else None."""

    def __init__(self, members, clock=time.monotonic):
        self.members, self.clock = members, clock
        self.last_sample = self.moved_at = clock()
        self.seen = None
        self.summary = {"samples": 0, "longest_quiet_seconds": 0.0, "cpu_seconds": 0.0, "io_bytes": 0,
                        "output_bytes": 0, "stopped_quiet": False}

    def sample(self, output_bytes):
        now = self.clock()
        if now - self.last_sample < PROGRESS_SAMPLE_SECONDS:
            return None
        self.last_sample = now
        try:
            pids = self.members()
        except (OSError, RuntimeError, ValueError):
            pids = set()
        usage = {pid: value for pid in sorted(pids) if (value := _proc_usage(pid)) is not None}
        seen = (output_bytes, usage)
        summary = self.summary
        summary["samples"] += 1
        summary["output_bytes"] = output_bytes
        summary["cpu_seconds"] = max(summary["cpu_seconds"],
                                     round(sum(t for t, _ in usage.values()) / os.sysconf("SC_CLK_TCK"), 2))
        summary["io_bytes"] = max(summary["io_bytes"], sum(io for _, io in usage.values()))
        if seen != self.seen:
            self.seen, self.moved_at = seen, now
            return None
        quiet = now - self.moved_at
        summary["longest_quiet_seconds"] = max(summary["longest_quiet_seconds"], round(quiet, 1))
        if quiet >= PROGRESS_QUIET_SECONDS:
            summary["stopped_quiet"] = True
            return (f"sandbox made no progress for {PROGRESS_QUIET_SECONDS:.0f} seconds: no output, and no CPU or I/O "
                    "in any of its processes")
        return None


class _AggregateContainment:
    def __init__(self, limits=None):
        self.workspace = limits is not None
        self.limits = dict(AGGREGATE_LIMITS if limits is None else limits)
        self.name = "rocko-qualification-" + uuid.uuid4().hex
        self.leaves = []
        self.controllers = {}
        self.version = None
        self.enforced = False
        self.cleanup_outcome = None

    def _leaf(self, mount):
        leaf = mount / self.name
        if leaf not in self.leaves:
            leaf.mkdir(mode=0o700)
            self.leaves.append(leaf)
        return leaf

    def setup(self):
        mounts = _cgroup_mounts()
        for mount in (Path("/sys/fs/cgroup"), Path("/sys/fs/cgroup/unified")):
            if mounts.get(mount, (None,))[0] != "cgroup2":
                continue
            enabled = set(_read_control(mount / "cgroup.subtree_control").split())
            if not {"memory", "pids", "cpu"} <= enabled:
                continue
            self.version = 2
            leaf = self._leaf(mount)
            self.controllers = {name: leaf for name in ("memory", "pids", "cpu")}
            quota = str(self.limits["cpu_quota_us"]) + " " + str(self.limits["cpu_period_us"])
            for name, value in (("memory.max", self.limits["memory_bytes"]), ("memory.swap.max", 0),
                                ("pids.max", self.limits["pids"]), ("cpu.max", quota)):
                _set_control(leaf / name, value)
            if not (leaf / "cgroup.kill").is_file():
                raise RuntimeError("v2 cgroup.kill is required")
            self.enforced = True
            return
        self.version = 1
        if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            raise RuntimeError("v1 containment requires pidfd signaling")
        selected = {}
        for controller in ("memory", "pids", "cpu", "freezer"):
            choices = [path for path, (kind, options) in mounts.items() if kind == "cgroup" and controller in options]
            if len(choices) != 1:
                raise RuntimeError("required existing v1 controller mount is unavailable or ambiguous: " + controller)
            selected[controller] = choices[0]
        for controller, mount in selected.items():
            self.controllers[controller] = self._leaf(mount)
        memory = self.controllers["memory"]
        _set_control(memory / "memory.limit_in_bytes", self.limits["memory_bytes"])
        if not all((memory / name).is_file() for name in ("memory.memsw.limit_in_bytes", "memory.memsw.failcnt")):
            raise RuntimeError("v1 containment requires memsw limit and failure accounting interfaces")
        _set_control(memory / "memory.memsw.limit_in_bytes", self.limits["memory_bytes"])
        _set_control(self.controllers["pids"] / "pids.max", self.limits["pids"])
        _set_control(self.controllers["cpu"] / "cpu.cfs_period_us", self.limits["cpu_period_us"])
        _set_control(self.controllers["cpu"] / "cpu.cfs_quota_us", self.limits["cpu_quota_us"])
        if _read_control(self.controllers["freezer"] / "freezer.state") != "THAWED":
            raise RuntimeError("new freezer leaf is not thawed")
        self.enforced = True

    def attach(self):
        # Runs only in the standalone launcher's child, before exec.
        pid = str(os.getpid())
        for leaf in self.leaves:
            with (leaf / "cgroup.procs").open("w", encoding="ascii") as handle:
                handle.write(pid + "\n")
            if pid not in _read_control(leaf / "cgroup.procs").split():
                raise RuntimeError("child cgroup attachment failed")
        _limits(self.limits if self.workspace else None)

    def counters(self):
        values = {}
        if self.version == 1:
            values["memory.failcnt"] = int(_read_control(self.controllers["memory"] / "memory.failcnt"))
            memsw = self.controllers["memory"] / "memory.memsw.failcnt"
            values["memory.memsw.failcnt"] = int(_read_control(memsw))
        else:
            rows = dict(line.split() for line in _read_control(self.controllers["memory"] / "memory.events").splitlines())
            for key in ("max", "oom", "oom_kill"):
                values["memory.events." + key] = int(rows[key])
        rows = dict(line.split() for line in _read_control(self.controllers["pids"] / "pids.events").splitlines())
        values["pids.events.max"] = int(rows["max"])
        if any(value < 0 for value in values.values()):
            raise RuntimeError("invalid cgroup counter")
        return values

    def _members(self):
        members = set()
        for leaf in self.leaves:
            members.update(int(value) for value in _read_control(leaf / "cgroup.procs").split())
        if len(members) > max(64, self.limits["pids"]) or any(pid <= 0 for pid in members):
            raise RuntimeError("cgroup membership exceeds cleanup bound")
        return members

    def _kill_v1(self):
        freezer = self.controllers["freezer"]
        frozen = False
        try:
            with (freezer / "freezer.state").open("w", encoding="ascii") as handle:
                handle.write("FROZEN\n")
            frozen = True
            deadline = time.monotonic() + 2
            while _read_control(freezer / "freezer.state") != "FROZEN":
                if time.monotonic() >= deadline:
                    raise RuntimeError("owned freezer group did not freeze")
                time.sleep(0.02)
            for pid in sorted(self._members()):
                try:
                    descriptor = os.pidfd_open(pid)
                except ProcessLookupError:
                    continue
                try:
                    try:
                        membership = _read_control(Path("/proc") / str(pid) / "cgroup")
                    except FileNotFoundError:
                        continue
                    owned = any(
                        "freezer" in row[1].split(",") and row[2] == "/" + self.name
                        for line in membership.splitlines()
                        if len(row := line.split(":", 2)) == 3
                    )
                    if not owned:
                        raise RuntimeError("residual PID is not in the exact owned freezer group")
                    try:
                        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                finally:
                    os.close(descriptor)
        finally:
            if frozen:
                with (freezer / "freezer.state").open("w", encoding="ascii") as handle:
                    handle.write("THAWED\n")

    def cleanup(self):
        errors = []
        counters = None
        try:
            if self.leaves and self._members():
                if self.version == 2:
                    with (self.leaves[0] / "cgroup.kill").open("w", encoding="ascii") as handle:
                        handle.write("1\n")
                else:
                    self._kill_v1()
            deadline = time.monotonic() + 5
            while self.leaves and self._members():
                if time.monotonic() >= deadline:
                    raise RuntimeError("owned cgroup members remain after cleanup deadline")
                time.sleep(0.02)
        except Exception as exc:
            errors.append(type(exc).__name__ + ": " + str(exc)[:1000])
        if self.enforced:
            try:
                counters = self.counters()
            except Exception as exc:
                errors.append("counter read failed: " + str(exc)[:1000])
        remaining = []
        for leaf in reversed(self.leaves):
            try:
                if _read_control(leaf / "cgroup.procs"):
                    raise RuntimeError("owned leaf is not empty")
                leaf.rmdir()
            except Exception as exc:
                remaining.append(str(leaf))
                errors.append("owned leaf removal failed: " + str(exc)[:1000])
        self.cleanup_outcome = {"complete": not errors, "errors": errors, "remaining_leaves": remaining, "counters": counters}
        return self.cleanup_outcome

    def receipt(self):
        return {"enforced": self.enforced, "cgroup_version": self.version, "limits": dict(self.limits) if self.enforced else None, "cleanup": self.cleanup_outcome}


def _limits(workspace=None):
    import resource

    if workspace is None:
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:4])
        os.nice(10)  # A project run already has this from its bounded launch.
        bounds = (
            (resource.RLIMIT_AS, 8 * 1024 * 1024 * 1024),
            (resource.RLIMIT_CPU, QUALIFICATION_SECONDS),
            (resource.RLIMIT_NOFILE, 512),
            (resource.RLIMIT_FSIZE, 16 * 1024 * 1024),
            (resource.RLIMIT_CORE, 0),
        )
    else:
        # Real tools reserve address space and open many files. The cgroup bounds what they actually use,
        # and its quota sets the CPU amount, so the run keeps every usable CPU from its launch.
        bounds = (
            (resource.RLIMIT_NOFILE, min(4096, resource.getrlimit(resource.RLIMIT_NOFILE)[1])),
            (resource.RLIMIT_FSIZE, workspace["memory_bytes"]),
            (resource.RLIMIT_CORE, 0),
        )
    for kind, bound in bounds:
        resource.setrlimit(kind, (bound, bound))


def _copy_finished(descriptor):
    try:
        return bool(os.read(descriptor, 1))
    except BlockingIOError:
        return False


# Source258: a host generate step's kept files (the entry checks the same file bounds inside the sandbox).
MAX_KEEP_PATHS = 16
MAX_KEPT_FILE_BYTES = 32768
MAX_KEPT_BYTES = 128 * 1024
MAX_KEPT_REPLY_BYTES = 192 * 1024  # Base64 of MAX_KEPT_BYTES plus 16 paths of at most 512 bytes, with room.


def _kept_reply(raw, keep):
    """Source258: the entry's reply, checked again on the host: exactly the keep paths, UTF-8 text, within bounds."""
    import base64
    if len(raw) > MAX_KEPT_REPLY_BYTES:
        return None, 'kept output exceeds its bound'
    try:
        reply = json.loads(raw)
    except (ValueError, RecursionError):
        reply = None
    if isinstance(reply, dict) and set(reply) == {'refused'} and isinstance(reply['refused'], str):
        return None, 'kept output refused: ' + reply['refused'][:500]
    files = reply.get('files') if isinstance(reply, dict) and set(reply) == {'files'} else None
    if not isinstance(files, dict) or set(files) != set(keep) or not all(isinstance(v, str) for v in files.values()):
        return None, 'the generate step returned no readable kept files'
    total = 0
    for path in sorted(files):
        try:
            data = base64.b64decode(files[path], validate=True)
            data.decode('utf-8')
        except ValueError:
            return None, f'kept file {path} is not UTF-8 text'
        if len(data) > MAX_KEPT_FILE_BYTES:
            return None, (f'kept file {path} is {len(data)} bytes; each kept file is at most {MAX_KEPT_FILE_BYTES} '
                          'bytes of UTF-8 text')
        total += len(data)
    if total > MAX_KEPT_BYTES:
        return None, f'kept files are {total} bytes together; together they are at most {MAX_KEPT_BYTES} bytes'
    return dict(sorted(files.items())), None


def _base_interpreter():
    """sw21: group_launch.base_interpreter(), the image's own interpreter even under a wrapped start. Loaded from the
    file beside this one, because this file also runs by path, outside the package (workspace_run_worker, the
    baseline); group_launch is standard library only."""
    import importlib.util
    beside = Path(__file__).resolve().with_name("group_launch.py")
    spec = importlib.util.spec_from_file_location("ar_group_launch", beside)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.base_interpreter()


def _run_seconds(workspace_command, workspace_timeout_seconds, baseline_tests):
    """The sandbox wall clock: a project run's own validated bound, else the baseline's or the candidate run's."""
    if workspace_command is not None:
        return workspace_timeout_seconds
    return BASELINE_SECONDS if baseline_tests is not None else QUALIFICATION_SECONDS


def qualify(candidate_root, *, baseline_tests=None, cancellation=None, workspace_command=None,
            workspace_timeout_seconds=15, workspace_box=None, copied_marker=None, workspace_keep=None):
    if sys.platform != "linux":
        raise RuntimeError("behavioral qualification requires Linux bubblewrap")
    bwrap = Path("/usr/bin/bwrap")
    if not bwrap.is_file() or not os.access(bwrap, os.X_OK):
        raise RuntimeError("required /usr/bin/bwrap is unavailable")
    candidate = Path(candidate_root).resolve(strict=True)
    if not candidate.is_dir() or (workspace_command is None and not (candidate / "src").is_dir()):
        raise ValueError("candidate root must contain src")
    if workspace_command is not None:
        if baseline_tests is not None:
            raise ValueError('Workspace runs are separate from candidate qualification')
        if (not isinstance(workspace_command, (tuple, list)) or not 1 <= len(workspace_command) <= 33
                or workspace_command[0] not in {'python', 'bash', 'node'}
                or any(not isinstance(arg, str) or '\x00' in arg or len(arg.encode()) > 4096 for arg in workspace_command)
                or sum(len(arg.encode()) for arg in workspace_command[1:]) > 16384
                or type(workspace_timeout_seconds) is not int
                or not 1 <= workspace_timeout_seconds <= MAX_WORKSPACE_SECONDS):
            raise ValueError('Workspace command or duration is outside its bound')
    if workspace_keep is not None and (
            workspace_command is None or not isinstance(workspace_keep, (list, tuple))
            or not 1 <= len(workspace_keep) <= MAX_KEEP_PATHS or len(set(workspace_keep)) != len(workspace_keep)
            or any(not isinstance(p, str) or not p or len(p.encode()) > 512 or p.startswith('/')
                   or any(c in p for c in '\\:\x00\n\r')
                   or any(part in {'', '.', '..', '.git', '.recovery', '__pycache__'} for part in p.split('/'))
                   for p in workspace_keep)):
        raise ValueError('Workspace keep paths are outside their bound')
    if baseline_tests is not None:
        if (not isinstance(baseline_tests, (tuple, list)) or not 1 <= len(baseline_tests) <= 32
                or len(set(baseline_tests)) != len(baseline_tests)
                or any(not isinstance(name, str) or Path(name).name != name
                       or not name.startswith('test_') or not name.endswith('.py')
                       or not Path(name).stem.isidentifier() for name in baseline_tests)):
            raise ValueError('baseline requires 1..32 distinct direct test_*.py names')
    checker = Path(__file__).resolve().with_name(
        'workspace_run_command.py' if workspace_command is not None else
        "self_build_regression_checks.py" if baseline_tests is None else "self_build_baseline_checks.py")
    if checker.is_symlink() or not checker.is_file():
        raise RuntimeError("installed host regression checker is missing")
    python = Path(_base_interpreter()).resolve(strict=True)  # sw21: never a wrapped start's launcher
    if not python.is_relative_to(Path("/usr")):
        raise RuntimeError("sandbox Python must reside under /usr")
    command = [
        str(bwrap), "--unshare-all", "--die-with-parent", "--new-session",
        "--clearenv", "--cap-drop", "ALL",
    ]
    for directory in (("/usr", "/lib", "/lib64", "/bin") if workspace_command is not None else ("/usr", "/lib", "/lib64")):
        if Path(directory).exists():
            command.extend(("--ro-bind", directory, directory))
    box = None if workspace_command is None else (workspace_limits() if workspace_box is None else workspace_box)
    log_limit = MAX_LOG_BYTES if box is None else MAX_WORKSPACE_LOG_BYTES
    # A pipe, not a shared folder: nothing the run does can reach a host path through it.
    copy_pipe = None if box is None else os.pipe()
    keep_pipe = None if workspace_keep is None else os.pipe()  # Source258: the kept files come back here.
    kept_raw = bytearray()
    copied = False
    # A run gets a throwaway writable project: the entry copies /source here. It's memory the cgroup already
    # bounds, it goes with the sandbox, and nothing reaches a disk.
    project = (("--ro-bind", str(candidate), "/candidate") if box is None else
               ("--ro-bind", str(candidate), "/source", "--size", str(box["memory_bytes"] // 2), "--tmpfs", "/candidate"))
    command.extend((
        *project,
        "--ro-bind", str(checker), "/host-checks.py",
        "--proc", "/proc", "--dev", "/dev",
        "--size", "134217728" if box is None else str(box["memory_bytes"] // 2), "--tmpfs", "/tmp",
        "--setenv", "PATH", "/usr/bin:/usr/local/bin" if box is None else WORKSPACE_PATH,
        "--setenv", "HOME", "/tmp", "--setenv", "TMPDIR", "/tmp",
        *(() if copy_pipe is None else ("--setenv", "ROCKO_COPY_FD", str(copy_pipe[1]))),
        *(() if keep_pipe is None else ("--setenv", "ROCKO_KEEP_FD", str(keep_pipe[1]),
                                        "--setenv", "ROCKO_KEEP", json.dumps(list(workspace_keep)))),
        *(() if box is None else ("--symlink", str(python), WORKSPACE_ALIAS_DIR + "/python")),
        "--chdir", "/tmp", str(python), "-I", "-B", "/host-checks.py",
    ))
    alone = ()
    if baseline_tests is not None:
        command.extend(baseline_tests)
    elif workspace_command is None:
        alone = tuple(changed_candidate_tests(candidate))
        command.extend(alone)
    if workspace_command is not None:
        command.extend(workspace_command)
        command.append(str(python))
    reason = None
    process = None
    progress = None  # Source306: set once the run starts.
    output = ""
    log_sha256 = None
    size = 0
    aggregate = _AggregateContainment() if box is None else _AggregateContainment(box)
    try:
        aggregate.setup()
        # Verify required accounting interfaces before any candidate dispatch.
        if any(aggregate.counters().values()):
            raise RuntimeError("new cgroup has nonzero resource failure counters")
        with tempfile.TemporaryFile(mode="w+b") as log:
            try:
                if cancellation is not None and cancellation():
                    raise InterruptedError('sandbox cancelled before dispatch')
                if copy_pipe is not None:
                    os.set_blocking(copy_pipe[0], False)
                if keep_pipe is not None:
                    os.set_blocking(keep_pipe[0], False)
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    start_new_session=True, preexec_fn=aggregate.attach, close_fds=True,
                    pass_fds=(() if copy_pipe is None else (copy_pipe[1],))
                             + (() if keep_pipe is None else (keep_pipe[1],)),
                )
                deadline = time.monotonic() + _run_seconds(workspace_command, workspace_timeout_seconds, baseline_tests)
                progress = _RunProgress(aggregate._members) if workspace_command is not None else None  # Source306

                def note_copy():
                    nonlocal copied
                    if copy_pipe is not None and not copied and _copy_finished(copy_pipe[0]):
                        copied = True
                        if copied_marker is not None:
                            Path(copied_marker).touch()

                def drain_kept():
                    # Read while the run goes, so a reply bigger than the pipe's buffer never blocks the entry.
                    while keep_pipe is not None and len(kept_raw) <= MAX_KEPT_REPLY_BYTES:
                        try:
                            chunk = os.read(keep_pipe[0], 65536)
                        except BlockingIOError:
                            return
                        if not chunk:
                            return
                        kept_raw.extend(chunk)

                while process.poll() is None:
                    note_copy()
                    drain_kept()
                    if cancellation is not None and cancellation():
                        reason = "sandbox cancellation requested"
                        break
                    if os.fstat(log.fileno()).st_size >= log_limit:
                        reason = "sandbox log limit reached"
                        break
                    if time.monotonic() >= deadline:
                        reason = "sandbox deadline exceeded"
                        break
                    if progress is not None:
                        quiet = progress.sample(os.fstat(log.fileno()).st_size)
                        if quiet is not None:
                            reason = quiet
                            break
                    time.sleep(0.05)
                note_copy()
                drain_kept()
            finally:
                if process is not None and process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                # Cleanup descendants even if Popen or process handling raises.
                aggregate.cleanup()
                if process is not None:
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        reason = "sandbox process could not be reaped within deadline"
            size = os.fstat(log.fileno()).st_size
            if size >= log_limit:
                reason = "sandbox log limit reached"
            log.seek(0)
            raw_output = log.read(log_limit)
            if (workspace_command is not None and size < log_limit and len(raw_output) == size
                    and process is not None and process.returncode is not None
                    and aggregate.cleanup_outcome["complete"] is True):
                # Bind stable complete raw output, not its decoded tail.
                # At the kernel file-size cap, output may be truncated.
                # Incomplete capture or unconfirmed writers have no full digest.
                log_sha256 = hashlib.sha256(raw_output).hexdigest()
            output = raw_output.decode("utf-8", errors="replace")
    except Exception as exc:
        reason = type(exc).__name__ + ": " + str(exc)[:2000]
    finally:
        if aggregate.cleanup_outcome is None:
            aggregate.cleanup()
        for descriptor in (*(copy_pipe or ()), *(keep_pipe or ())):
            os.close(descriptor)
    if box is not None and process is not None and not copied:
        reason = reason or "The project could not be copied into the run"
    cleanup = aggregate.cleanup_outcome
    if not cleanup["complete"]:
        reason = "aggregate containment cleanup incomplete"
    elif cleanup["counters"] is None or (workspace_command is None and any(cleanup["counters"].values())):
        # A run's own exit code decides. Page cache alone can touch the memory limit in a run that passes.
        reason = reason or "aggregate memory or PID limit hit, or accounting unavailable"
    if workspace_command is not None:
        returncode = None if process is None else process.returncode
        complete = reason is None and aggregate.enforced and cleanup['complete'] and returncode is not None
        kept = None
        if keep_pipe is not None and complete and returncode == 0:
            # Source258: only a run that finished on its own; a killed, timed-out or cancelled one keeps nothing.
            kept, refusal = _kept_reply(bytes(kept_raw), workspace_keep)
            if refusal is not None:
                reason, complete = refusal, False
        return {'schema_version':1, 'outcome':'completed' if complete else 'failed',
                'coverage':'bounded offline workspace command; not candidate qualification or review',
                'reason':reason, 'returncode':returncode, 'aggregate_containment':aggregate.receipt(),
                'limit_hits':{key: value for key, value in (cleanup['counters'] or {}).items() if value},
                'log_bytes':size, 'log_tail':output[-(1000 if keep_pipe is not None else 12000):],
                'log_sha256':log_sha256, 'failure_lines':_failure_lines(output), 'workspace_changes_retained':False,
                **({} if progress is None else {'progress': progress.summary}),  # Source306
                **({} if keep_pipe is None else {'kept_files': kept})}
    child = _completion(output, baseline=baseline_tests is not None, alone=alone)
    valid = child is not None
    returncode = None if process is None else process.returncode
    passed = (reason is None and aggregate.enforced and cleanup["complete"] and returncode == 0
              and valid and (baseline_tests is not None or child['outcome'] == 'passed'))
    if reason is None and valid and baseline_tests is None and child['outcome'] == 'failed':
        reason = "host or candidate regression tests failed"
    return {
        "schema_version": 1,
        "outcome": ("passed" if baseline_tests is None else "completed") if passed else "failed",
        "coverage": ("deterministic harness regressions; no GPU, model or UI qualification" if baseline_tests is None
                     else "changed candidate tests against verified original code; not candidate qualification or review"),
        "reason": reason if reason else (None if passed else "sandbox exit or structured test completion failed"),
        "returncode": returncode,
        "aggregate_containment": aggregate.receipt(),
        "completion": child if valid else None,
        "log_bytes": size,
        "log_tail": output[-12000:],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-root", required=True)
    parser.add_argument("--baseline-test", action="append")
    arguments = parser.parse_args()
    cancelled = False
    def request_stop(_signal, _frame):
        nonlocal cancelled
        cancelled = True
    previous = signal.signal(signal.SIGTERM, request_stop)
    try:
        receipt = qualify(arguments.candidate_root, baseline_tests=arguments.baseline_test,
                          cancellation=lambda: cancelled)
    except Exception as exc:
        receipt = {"schema_version": 1, "outcome": "failed", "error_type": type(exc).__name__, "reason": str(exc)[:2000]}
    finally:
        signal.signal(signal.SIGTERM, previous)
    print(json.dumps(receipt, ensure_ascii=True, allow_nan=False))
    return 0 if receipt["outcome"] in {"passed", "completed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
