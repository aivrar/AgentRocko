"""Exact local process-incarnation observation without third-party dependencies."""

from __future__ import annotations

import os
import re
import sys
import signal
import time
from contextlib import contextmanager
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


MAX_PROCESS_STAT_BYTES = 16_384
MAX_PROCESS_ID = 4_294_967_295
MAX_SESSION_PROCESS_ENTRIES = 65_536
SESSION_OBSERVATION_SECONDS = 1.0


class _SessionMemberExecuting(Exception):
    """A read found a member of the observed group or session that can still execute."""


def _read_process_file(path: Path) -> bytes | None:
    """sw29: a file of a process that is gone when it is opened or read is None (the process ended); every other
    failure stays an error, and so unknown, as before."""
    try:
        with path.open("rb") as stream:
            return stream.read(MAX_PROCESS_STAT_BYTES + 1)
    except (FileNotFoundError, ProcessLookupError):
        return None


def _linux_session_absent(session_id: int, *, proc_root: Path = Path("/proc")) -> bool:
    """Conservative, bounded observation. True means: no member of this group or session was seen able to execute in
    three full passes over proc_root. It is an observation, not a proof.

    sw29: unrelated processes that start or end anywhere in the distro meanwhile no longer make the answer unknown.
    Three passes, each over a fresh listing taken after the previous pass ended; every pid of each listing is read.
    Each read is judged as what that pid is at that moment (a recycled pid is read as its new incarnation). An
    executing member, or a zombie member whose threads are not exactly one, answers False at once.
    A process that is gone when its stat or status is opened or read (FileNotFoundError, ProcessLookupError) counts
    as gone. Every other failure is unknown and answers False, as before: a permission error, a malformed or
    oversize record, a pid field that does not match its folder, the deadline, the entry bound.
    Not caught: a member born after the last listing was taken (or after its pid's place in a listing was passed)
    whose parent is gone before its own read. A descendant that calls setsid leaves the session and is not looked
    for (it needs stronger OS containment; before sw29 such a fork during the look happened to make that one call
    unknown, and the next call answered absent all the same). proc_root is assumed not to hide AR's own workers
    from AR's user (no hidepid mount): a hidden process would look gone. No signal is sent and nothing is reaped."""
    deadline = time.monotonic() + SESSION_OBSERVATION_SECONDS

    def snapshot():
        pids = set()
        with os.scandir(proc_root) as entries:
            for entry in entries:
                if time.monotonic() >= deadline:
                    raise OSError("session observation timed out")
                if entry.name.isascii() and entry.name.isdecimal():
                    pids.add(entry.name)
                    if len(pids) > MAX_SESSION_PROCESS_ENTRIES:
                        raise OSError("session observation exceeds process bound")
        return pids

    def read(pids):
        for pid in sorted(pids):
            if time.monotonic() >= deadline:
                raise OSError("session observation timed out")
            raw = _read_process_file(proc_root / pid / "stat")
            if raw is None:
                continue  # Gone: it can no longer execute.
            boundary = raw.rfind(b") ")
            if (boundary < 1 or len(raw) > MAX_PROCESS_STAT_BYTES
                    or raw.split(b" ", 1)[0] != pid.encode("ascii")):
                raise OSError("unrecognized process record")
            fields = raw[boundary + 2:].split()
            if fields[:1] == [b"X"] and len(fields) > 3 and fields[2] == fields[3] == b"-1":
                # sw29 (variant): a dead process being released (state X) no longer reports its group or session
                # (-1). It cannot execute, and a thread-group leader reaches X only after every thread ended.
                continue
            if len(fields) <= 19 or not all(fields[i].isdigit() for i in (2, 3, 19)):
                raise OSError("unrecognized process identity")
            group, session = int(fields[2]), int(fields[3])
            if group == session_id or session == session_id:
                if fields[0] not in {b"Z", b"X", b"x"}:
                    raise _SessionMemberExecuting
                # A zombie thread-group leader can still have executing threads.
                # Only singleton retained status is absence evidence here.
                status = _read_process_file(proc_root / pid / "status")
                if status is None:
                    continue  # Reaped since its stat was read: gone.
                threads = [line.split(b":", 1)[1].strip() for line in status.splitlines()
                           if line.startswith(b"Threads:")]
                if len(status) > MAX_PROCESS_STAT_BYTES or threads != [b"1"]:
                    raise _SessionMemberExecuting

    try:
        for _ in range(3):
            read(snapshot())  # sw29: every pid of each listing, so a recycled pid is read again as what it now is.
        return True
    except (_SessionMemberExecuting, OSError):
        return False


def process_group_execution_absent(group_id: int) -> bool:
    """Check a POSIX group and, on Linux, its session-leader identity too.

    AR launches native workers as session leaders. Ninja and similar tools
    create child groups in that same session; killpg(group, 0) alone misses
    them. This only observes. Unknown children are never signalled by guesswork.
    Descendants that create a new session still need stronger OS containment.
    """
    group_id = _pid(group_id)
    if os.name != "posix":
        return False
    try:
        os.killpg(group_id, 0)
    except ProcessLookupError:
        return _linux_session_absent(group_id) if sys.platform.startswith("linux") else True
    except OSError:
        return False
    # killpg(0) also sees retained zombies. They cannot execute, but their
    # group/session must still be checked for living descendants. Never reap
    # another Popen owner's status or infer absence from the leader alone.
    return _linux_session_absent(group_id) if sys.platform.startswith("linux") else False


ProcessObservationState = Literal["running", "absent", "inaccessible", "unsupported"]
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}")


@contextmanager
def _retain_waitable_child(process):
    """Pin our original child number by retaining its wait status on Linux.

    The CPython Popen wait lock serializes all of this owner's poll/wait calls.
    WNOWAIT keeps an exited leader unreaped through a group signal. AR's Speech
    gateway has no other waitpid reaper or SIGCHLD handler. Unsupported handles
    or lost child ownership refuse; a later numeric birth check is not a pin.
    """
    required = ("waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT")
    lock = getattr(process, "_waitpid_lock", None)
    if (os.name != "posix" or not all(hasattr(os, key) for key in required)
            or lock is None or signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL):
        raise RuntimeError("Original child wait ownership is unavailable")
    if not lock.acquire(timeout=1):
        raise RuntimeError("Original child wait ownership is busy")
    try:
        if process.returncode is not None:
            raise RuntimeError("Original child was already reaped; no numeric signal is safe")
        result = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if result is not None and result.si_pid not in {0, process.pid}:
            raise RuntimeError("Child wait identity changed")
        yield result
    finally:
        lock.release()


def observe_unreaped_child_exit(process) -> int | None:
    """Observe our worker without freeing the leader PID before group cleanup."""
    if os.name != "posix":
        return process.poll()  # Observation only; group signalling remains POSIX-only.
    if process.returncode is not None:
        return process.returncode
    with _retain_waitable_child(process) as result:
        if result is None or result.si_pid == 0:
            return None
        return result.si_status if result.si_code == os.CLD_EXITED else -result.si_status


def signal_owned_child_group(process, process_start_token: str, signal_number: int) -> None:
    """Signal only a retained original session leader; never a recycled group."""
    with _retain_waitable_child(process):
        observed = observe_process_identity(process.pid, observed_at_ns=max(time.time_ns(), 1))
        if (observed.state != "running" or observed.process_start_token != process_start_token
                or os.getpgid(process.pid) != process.pid or os.getsid(process.pid) != process.pid):
            raise RuntimeError("Original worker session identity cannot be confirmed")
        os.killpg(process.pid, signal_number)


def signal_observed_process(
    pid: int, process_start_token: str, signal_number: int, *, is_owned: Callable[[int], bool],
) -> bool:
    """Signal one verified Linux process through a stable handle, never a group.

    Used for legacy non-child orphans where waitable-child ownership is absent.
    Caller supplies its exact namespace/parent check; metadata is verified while
    the opened handle is still tied to the same observed incarnation.
    """
    if os.name != "posix" or not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        raise RuntimeError("Stable orphan process handles are unavailable")
    fd = os.pidfd_open(_pid(pid), 0)
    try:
        before = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
        if before.exact_identity != (pid, process_start_token) or not is_owned(pid):
            return False
        after = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
        if after.exact_identity != before.exact_identity:
            return False
        signal.pidfd_send_signal(fd, signal_number, None, 0)
        return True
    finally:
        os.close(fd)


def _pid(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("pid must be an integer")
    if value < 1 or value > MAX_PROCESS_ID:
        raise ValueError(f"pid must be between 1 and {MAX_PROCESS_ID}")
    return value


def _positive_time(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("observed_at_ns must be an integer")
    if value < 1:
        raise ValueError("observed_at_ns must be positive")
    return value


@dataclass(frozen=True)
class ProcessIdentityObservation:
    """One bounded observation of an exact PID incarnation."""

    pid: int
    state: ProcessObservationState
    observed_at_ns: int
    method: str
    process_start_token: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        _pid(self.pid)
        _positive_time(self.observed_at_ns)
        if self.state not in {"running", "absent", "inaccessible", "unsupported"}:
            raise ValueError("state is unsupported")
        if not isinstance(self.method, str) or not self.method or len(self.method) > 64:
            raise ValueError("method must be 1..64 characters")
        if self.process_start_token is not None and (
            not isinstance(self.process_start_token, str)
            or _TOKEN_PATTERN.fullmatch(self.process_start_token) is None
        ):
            raise ValueError("process_start_token has an invalid format")
        if self.reason is not None and (
            not isinstance(self.reason, str) or not self.reason or len(self.reason) > 256
        ):
            raise ValueError("reason must be null or 1..256 characters")
        if self.state == "running":
            if self.process_start_token is None or self.reason is not None:
                raise ValueError("running observations require only a start token")
        elif self.process_start_token is not None:
            raise ValueError("non-running observations cannot contain a start token")

    @property
    def exact_identity(self) -> tuple[int, str] | None:
        if self.process_start_token is None:
            return None
        return self.pid, self.process_start_token


def _linux_boot_identity() -> str | None:
    try:
        with Path("/proc/sys/kernel/random/boot_id").open("rb") as stream:
            raw = stream.read(128).decode("ascii", "strict").strip().lower()
        if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", raw):
            return f"boot-{raw}"
    except (OSError, UnicodeDecodeError):
        pass
    try:
        with Path("/proc/stat").open("rb") as stream:
            for line in stream.read(MAX_PROCESS_STAT_BYTES).splitlines():
                if line.startswith(b"btime "):
                    parts = line.split()
                    if len(parts) == 2 and parts[1].isdigit():
                        return f"btime-{parts[1].decode('ascii')}"
    except OSError:
        pass
    return None


def _linux_process_identity(pid: int, observed_at_ns: int, *, require_live: bool = False) -> ProcessIdentityObservation:
    stat_path = Path("/proc") / str(pid) / "stat"
    try:
        with stat_path.open("rb") as stream:
            raw = stream.read(MAX_PROCESS_STAT_BYTES + 1)
    except (FileNotFoundError, ProcessLookupError):
        return ProcessIdentityObservation(
            pid=pid,
            state="absent",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="process_not_found",
        )
    except PermissionError:
        return ProcessIdentityObservation(
            pid=pid,
            state="inaccessible",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="permission_denied",
        )
    except OSError:
        return ProcessIdentityObservation(
            pid=pid,
            state="inaccessible",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="stat_unavailable",
        )
    if len(raw) > MAX_PROCESS_STAT_BYTES:
        return ProcessIdentityObservation(
            pid=pid,
            state="inaccessible",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="stat_exceeds_limit",
        )
    # Field two is a parenthesized command and may itself contain spaces or ')'.
    # The last ') ' therefore marks the only safe boundary before field three.
    boundary = raw.rfind(b") ")
    if boundary < 1:
        return ProcessIdentityObservation(
            pid=pid,
            state="inaccessible",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="stat_is_malformed",
        )
    fields = raw[boundary + 2 :].split()
    # The slice begins at field 3; Linux starttime is field 22, index 19 here.
    if len(fields) <= 19 or not fields[19].isdigit():
        return ProcessIdentityObservation(
            pid=pid,
            state="inaccessible",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="start_time_is_missing",
        )
    # Preserve zombie identity for process-group escalation. Once a caller has
    # completed that signal, it can distinguish execution from retained status.
    if require_live and fields[0] in {b"Z", b"X", b"x"}:
        return ProcessIdentityObservation(
            pid=pid,
            state="absent",
            observed_at_ns=observed_at_ns,
            method="linux-proc-stat",
            reason="process_has_exited",
        )
    ticks = fields[19].decode("ascii")
    boot_identity = _linux_boot_identity()
    token = (
        f"linux-proc-{boot_identity}-startticks-{ticks}"
        if boot_identity is not None
        else f"linux-proc-startticks-{ticks}"
    )
    return ProcessIdentityObservation(
        pid=pid,
        state="running",
        observed_at_ns=observed_at_ns,
        method="linux-proc-stat",
        process_start_token=token,
    )


def _windows_process_identity(pid: int, observed_at_ns: int) -> ProcessIdentityObservation:
    # Keep the platform import local so Linux can import and test this module.
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    error_access_denied = 5
    error_invalid_parameter = 87
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    get_process_times = kernel32.GetProcessTimes
    get_process_times.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    )
    get_process_times.restype = wintypes.BOOL
    get_exit_code_process = kernel32.GetExitCodeProcess
    get_exit_code_process.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    get_exit_code_process.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    handle = open_process(process_query_limited_information, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        state: ProcessObservationState = (
            "absent" if error == error_invalid_parameter else "inaccessible"
        )
        reason = (
            "process_not_found"
            if error == error_invalid_parameter
            else "permission_denied"
            if error == error_access_denied
            else f"open_process_error_{error}"
        )
        return ProcessIdentityObservation(
            pid=pid,
            state=state,
            observed_at_ns=observed_at_ns,
            method="windows-process-times",
            reason=reason,
        )
    creation = wintypes.FILETIME()
    exit_time = wintypes.FILETIME()
    kernel_time = wintypes.FILETIME()
    user_time = wintypes.FILETIME()
    try:
        exit_code = wintypes.DWORD()
        if not get_exit_code_process(handle, ctypes.byref(exit_code)):
            error = ctypes.get_last_error()
            return ProcessIdentityObservation(
                pid=pid,
                state="inaccessible",
                observed_at_ns=observed_at_ns,
                method="windows-process-times",
                reason=f"get_exit_code_error_{error}",
            )
        if exit_code.value != 259:
            return ProcessIdentityObservation(
                pid=pid,
                state="absent",
                observed_at_ns=observed_at_ns,
                method="windows-process-times",
                reason="process_has_exited",
            )
        if not get_process_times(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            error = ctypes.get_last_error()
            return ProcessIdentityObservation(
                pid=pid,
                state="inaccessible",
                observed_at_ns=observed_at_ns,
                method="windows-process-times",
                reason=f"get_process_times_error_{error}",
            )
    finally:
        close_handle(handle)
    return ProcessIdentityObservation(
        pid=pid,
        state="running",
        observed_at_ns=observed_at_ns,
        method="windows-process-times",
        process_start_token=(
            "windows-filetime-"
            f"{creation.dwHighDateTime:08x}{creation.dwLowDateTime:08x}"
        ),
    )


def observe_process_identity(
    pid: int,
    *,
    observed_at_ns: int,
    require_live: bool = False,
) -> ProcessIdentityObservation:
    """Observe one PID without treating access failure as process absence."""

    pid = _pid(pid)
    observed_at_ns = _positive_time(observed_at_ns)
    if sys.platform.startswith("linux") and Path("/proc").is_dir():
        return _linux_process_identity(pid, observed_at_ns, require_live=require_live)
    if os.name == "nt":
        return _windows_process_identity(pid, observed_at_ns)
    return ProcessIdentityObservation(
        pid=pid,
        state="unsupported",
        observed_at_ns=observed_at_ns,
        method="unsupported-platform",
        reason="exact_process_identity_is_unsupported",
    )


__all__ = [
    "MAX_PROCESS_ID",
    "MAX_PROCESS_STAT_BYTES",
    "ProcessIdentityObservation",
    "ProcessObservationState",
    "observe_process_identity",
]
