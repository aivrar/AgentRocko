"""Optional, dependency-free Codex and Grok CLI model adapters."""

from __future__ import annotations

import copy
import errno
import hashlib
import re
import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .bounded_json import BoundedJsonError, loads_bounded_json
from .chat_activity import activity_event
from .model_call_watch import CLI_LIMITS, CallWatch, attach_watch, learned_limits, record_call
from .model_provider import (
    MAX_MODEL_CONTENT_CHARS,
    MAX_MODEL_REQUEST_BYTES,
    CancellationSignal,
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelProviderError,
    ModelProviderCleanupError,
    ModelRequest,
    ModelResponseObservation,
    ModelRoute,
    ModelStreamEvent,
    ModelUsage,
)
from .model_tool_contracts import MAX_MODEL_TOOL_CALLS, ModelToolCall, named_tool, tidy_arguments
from .process_identity import observe_process_identity
from .operation_debug_log import OperationDebugLog
from .native_cli_diagnostics import exit_diagnostics
from .native_cli_error_text import save_error_text
from .native_json_diagnostics import document_key_labels, rejected_json_observation
from .runtime_limits import bounded_native_cpu_launch


MAX_NATIVE_CLI_STDOUT_BYTES = 8 * 1024 * 1024
MAX_NATIVE_CLI_STDERR_BYTES = 1 * 1024 * 1024
MAX_NATIVE_CLI_LINE_BYTES = 1 * 1024 * 1024
CONFIGURED_DEFAULT_MODEL = "configured-default"

_LOGGER = logging.getLogger(__name__)
_SAFE_INHERITED_ENVIRONMENT = frozenset(
    {
        "APPDATA",
        "CODEX_HOME",
        "COMSPEC",
        "GROK_HOME",
        "HOME",
        "HOMEDRIVE",
        "HOMEPATH",
        "LANG",
        "LOCALAPPDATA",
        "LOGNAME",
        "NUMBER_OF_PROCESSORS",
        "PATH",
        "PATHEXT",
        "PROGRAMDATA",
        "SHELL",
        "SSL_CERT_DIR",
        "SSL_CERT_FILE",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TERM",
        "TMP",
        "TMPDIR",
        "USER",
        "USERNAME",
        "USERPROFILE",
        "WINDIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    }
)


@dataclass(frozen=True)
class _CapturedProcess:
    returncode: int
    stdout: bytes
    stderr: bytes
    stdout_lines: tuple[tuple[bytes, int], ...]
    started_at_ns: int
    completed_at_ns: int
    started_monotonic_ns: int
    completed_monotonic_ns: int
    child_cpu_ms: float | None = None
    # Source326a: how many of the last `stdout_lines` were never handed to on_stdout_line (a reader delivered them
    # after the process loop's last look).
    stdout_unread: int = 0
    # Source327a (review F7): rolling lines dropped undelivered that no "lines dropped" line has told of yet (the
    # reader's last drain dropped them after the process loop's last look).
    stdout_dropped_untold: int = 0
    # Slice 5 (a): why the process ended, from its lifecycle ("native_cli_exited": AR recorded no stop of its own).
    stop_reason: str | None = None
    # Review round (8): why a cancelled call was cancelled (model_cancellation.CANCEL_CAUSES), for its limit.
    cancel_cause: str | None = None


_PREFIX_DIGEST_SIZES = (4096, 8192, 16384, 32768, 65536, 131072, 262144)
# Slice 5 (a): which limit each of AR's own process stops is. Review round (8): a watch stop names the WatchLimits
# field it ran past; a deadline cancel names its deadline; a stop that is no limit gets none.
_STOP_LIMITS = {"timeout": "call_seconds", "output_limit": "output_bytes"}
_WATCH_LIMITS = {"no_start": "first_event", "gone_quiet": "quiet", "thinking_too_long": "thinking",
                 "thinking_used_reply": "thinking_tokens"}
_DEADLINE_CAUSES = frozenset({"workflow_deadline", "application_deadline"})


def _exit_signal(returncode) -> int | None:
    """Review round (7): the signal that ended a process: a negative return code, or 128+N as the sandbox (bwrap)
    reports a child a signal ended."""
    if type(returncode) is not int:
        return None
    return -returncode if returncode < 0 else returncode - 128 if 128 < returncode <= 192 else None


def _failure_block(error, process, message: str, details: Mapping[str, Any]) -> dict:
    """Slice 5 (a): the failure row's `failure` block: the error's code; who ended the process; which limit; its exit
    code and signal. Review round (7)(8): stopped_by is the lifecycle's own stop without the "native_cli_" prefix;
    with no stop of AR's recorded, "not_by_ar" only when the process ended by itself with a plain exit code, and
    "not_recorded" when a signal ended it (nobody recorded who sent it). limit is a limit's name: the WatchLimits field
    a watch stop ran past, the call's own limits (_STOP_LIMITS), or the deadline a deadline cancel names; else none.
    The kind: the one connection error the CLI's summaries name (native_cli_diagnostics' transport word), else what
    the code says. Typed values only. Never raises."""
    try:
        from .log_failure import FAILURE_KIND_KINDS, failure_fields
        named = {row.get("transport") for row in details.get("summaries") or () if isinstance(row, Mapping)} - {None}
        reason = getattr(process, "stop_reason", None)
        returncode = process.returncode if type(process.returncode) is int else None
        signal = _exit_signal(returncode)
        stopped_by = (None if not isinstance(reason, str)
                      else ("not_recorded" if signal is not None else "not_by_ar") if reason == "native_cli_exited"
                      else reason.removeprefix("native_cli_"))
        watch_reason = getattr(error, "watch_reason", None)
        cause = getattr(process, "cancel_cause", None)
        limit = (_WATCH_LIMITS.get(watch_reason) if stopped_by == "watch_stopped"
                 else cause if stopped_by == "cancelled" and cause in _DEADLINE_CAUSES
                 else _STOP_LIMITS.get(stopped_by))
        return failure_fields(
            kind=FAILURE_KIND_KINDS.get(next(iter(named))) if len(named) == 1 else None,
            code=error.code if isinstance(getattr(error, "code", None), str) else None, words=message,
            returncode=returncode, signal=signal, stopped_by=stopped_by, limit=limit)
    except Exception:
        return {}


def _zombie_cpu_ms(pid: int) -> float | None:
    """CPU time of an exited, still-unreaped child plus the descendants it reaped (Linux only)."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            # After the parenthesised command name: state is field 3, so utime, stime,
            # cutime and cstime (fields 14-17) are indexes 11-14.
            fields = handle.read().rsplit(b")", 1)[1].split()
        ticks = sum(int(fields[index]) for index in (11, 12, 13, 14))
        if ticks == 0:
            return None  # No CLI starts in under one clock tick: a broken wait chain, not a measurement.
        return ticks * 1000.0 / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _json_schema_argument(command: Sequence[str]) -> str | None:
    """The schema text passed with --json-schema (Grok builds it inside its command)."""
    for index, part in enumerate(command[:-1]):
        if part == "--json-schema":
            return str(command[index + 1])
    return None


def _prefix_digests(body: bytes) -> dict[str, str]:
    """Equal digests across calls mean an identical leading block; the text is never recorded."""
    return {str(size): hashlib.sha256(body[:size]).hexdigest()
            for size in _PREFIX_DIGEST_SIZES if len(body) >= size}


def _flag_names(command: Sequence[str]) -> list[str]:
    """Option names only: no values, paths or free text can pass the pattern."""
    names = (str(part).split("=", 1)[0] for part in command if str(part).startswith("-"))
    return [name for name in names if re.fullmatch(r"--?[A-Za-z][A-Za-z0-9-]{0,47}", name)][:40]


class _NativeCliTerminalFailure(ModelProviderError):
    """An explicit terminal protocol failure, with output retained after cleanup."""

    captured_process: _CapturedProcess | None = None


@runtime_checkable
class NativeProcessObserver(Protocol):
    """Explicit lifecycle sink for one native CLI child process."""

    def process_started(
        self,
        *,
        pid: int,
        process_start_token: str,
        started_at_ns: int,
    ) -> None: ...

    def process_stopped(
        self,
        *,
        pid: int,
        process_start_token: str,
        stopped_at_ns: int,
        reason: str,
    ) -> None: ...


class _PipeCapture:
    # Source291: what a dropped over-long line leaves in a rolling capture, so the job watch still counts an event.
    DROPPED_LINE = b'{"type":"ar.line_dropped"}\n'

    def __init__(self, maximum: int, *, lines: bool = False, rolling: bool = False) -> None:
        self.maximum = maximum
        self.capture_lines = lines
        self.rolling = rolling and lines
        self.keep_newest = rolling and not lines  # Source321a: a job's error output, read in chunks, not lines.
        self.buffer = bytearray()
        self.lines: list[tuple[bytes, int]] = []
        self.overflow = threading.Event()
        self.dropped_lines = 0
        self.lines_released = 0  # Rolling: lines dropped from the front, each already delivered.
        self.delivered = 0  # Lines handed to the owner thread, counted from the first line ever read.
        self.undelivered_dropped = 0  # Source327a (item 4): rolling lines dropped before they could be delivered.
        self._owed = 0  # Of those, the ones the owner thread has not been told about yet.
        self._lock = threading.Lock()

    def take_new(self) -> list[tuple[bytes, int]]:
        """The owner thread's lines not yet delivered, in order. Source327a (item 4): when lines were dropped before
        they could be delivered, one line that says how many comes first (they were the oldest), so the owner still
        counts an event for them, as it does for a dropped over-long line."""
        with self._lock:
            pending = self.lines[self.delivered - self.lines_released:]
            self.delivered += len(pending)
            if self._owed:
                pending = [(b'{"type":"ar.line_dropped","count":%d}\n' % self._owed, time.monotonic_ns()), *pending]
                self._owed = 0
            return pending

    def _keep(self, chunk: bytes, observed_at: int) -> None:
        """Rolling: the newest lines within the bound; a line leaves only after it was delivered.
        Source327a (item 4): unless delivery has fallen a whole further bound behind. Before, undelivered lines had
        no bound at all: an owner thread held up (a slow line handler) let the capture grow for as long as the CLI
        printed. Past twice the bound the oldest undelivered lines go, counted (`undelivered_dropped`, and one line
        to the owner: take_new)."""
        self.buffer.extend(chunk)
        self.lines.append((chunk, observed_at))
        while (len(self.buffer) > self.maximum and len(self.lines) > 1
               and self.lines_released < self.delivered):
            first, _ = self.lines.pop(0)
            del self.buffer[:len(first)]
            self.lines_released += 1
        while len(self.buffer) > 2 * self.maximum and len(self.lines) > 1:
            first, _ = self.lines.pop(0)
            del self.buffer[:len(first)]
            self.lines_released += 1
            self.delivered += 1  # It will never be handed over: counted as passed, so the next one is the next.
            self.undelivered_dropped += 1
            self._owed += 1

    def read(self, pipe: Any) -> None:
        try:
            if self.capture_lines:
                while True:
                    chunk = pipe.readline(MAX_NATIVE_CLI_LINE_BYTES + 1)
                    if not chunk:
                        return
                    observed_at = time.monotonic_ns()
                    if len(chunk) > MAX_NATIVE_CLI_LINE_BYTES:
                        if not self.rolling:
                            self.overflow.set()
                            return
                        while chunk and not chunk.endswith(b"\n"):  # Skip the rest of the long line.
                            chunk = pipe.readline(MAX_NATIVE_CLI_LINE_BYTES + 1)
                        self.dropped_lines += 1
                        with self._lock:
                            self._keep(self.DROPPED_LINE, observed_at)
                        continue
                    if self.rolling:
                        with self._lock:
                            self._keep(chunk, observed_at)
                        continue
                    if len(self.buffer) + len(chunk) > self.maximum:
                        self.overflow.set()
                        return
                    self.buffer.extend(chunk)
                    self.lines.append((chunk, observed_at))
            else:
                while True:
                    chunk = pipe.read(8192)
                    if not chunk:
                        return
                    if len(self.buffer) + len(chunk) > self.maximum and not self.keep_newest:
                        self.overflow.set()
                        return
                    self.buffer.extend(chunk)
                    if len(self.buffer) > self.maximum:
                        # Source321a: a long job is not stopped for what its CLI printed in all; the newest stays.
                        del self.buffer[:len(self.buffer) - self.maximum]
        finally:
            pipe.close()


def _cancelled(signal_value: CancellationSignal | None) -> bool:
    return signal_value is not None and signal_value.is_set()


def _observe_owned_child_exit(process: subprocess.Popen[bytes]) -> int | None:
    """Observe POSIX exit without releasing the owned session leader PID."""
    if os.name != "posix":
        return process.poll()
    if process.returncode is not None or not all(
        hasattr(os, name) for name in ("waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT")
    ):
        raise ModelProviderError(
            "cli_cleanup_failed", "native CLI child ownership cannot be confirmed"
        )
    try:
        result = os.waitid(
            os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT
        )
    except (OSError, ValueError):
        raise ModelProviderError(
            "cli_cleanup_failed", "native CLI child ownership cannot be confirmed"
        ) from None
    if result is None or result.si_pid == 0:
        return None
    if result.si_pid != process.pid:
        raise ModelProviderError(
            "cli_cleanup_failed", "native CLI child ownership cannot be confirmed"
        )
    return result.si_status if result.si_code == os.CLD_EXITED else -result.si_status


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        # start_new_session=True makes this owned, unreaped child the group leader.
        # Never signal a numeric group after losing the child reservation.
        _observe_owned_child_exit(process)
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError:
            pass  # A failed TERM must not skip the KILL below (auditor's batched list).
        grace_deadline = time.monotonic() + 2
        while _observe_owned_child_exit(process) is None:
            if time.monotonic() >= grace_deadline:
                break
            time.sleep(0.01)
        # Leader exit does not establish descendant exit. Keep it unreaped while
        # killing remaining group members, including descendants ignoring TERM.
        _observe_owned_child_exit(process)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    if process.poll() is not None:
        return
    # A slow taskkill must still end the tree, not only the parent (auditor's batched list): one longer try.
    try:
        for seconds in (2, 10):
            try:
                done = subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=seconds,
                )
                if done.returncode == 0 or process.poll() is not None:
                    break
                # Source292: a failed taskkill (not a timeout) also gets the longer second try.
                _LOGGER.warning("taskkill /T failed with %s for pid %s", done.returncode, process.pid)
            except (subprocess.TimeoutExpired, OSError) as error:
                _LOGGER.warning("taskkill /T did not finish for pid %s: %s", process.pid, type(error).__name__)
                continue
    finally:
        if process.poll() is None:
            process.kill()


class _NativeProcessLifecycle:
    """Bind and retire one exact child incarnation around bounded execution."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        observer: NativeProcessObserver | None,
        *,
        started_at_ns: int,
    ) -> None:
        self.process = process
        self.observer = observer
        self.started_at_ns = started_at_ns
        self.process_start_token: str | None = None
        self.stop_reason = "native_cli_exited"
        self.cancel_cause: str | None = None  # Review round (8): why a cancel was asked (CANCEL_CAUSES).
        self.bound = False
        self.pipe_threads: list[threading.Thread] = []

    def __enter__(self) -> "_NativeProcessLifecycle":
        try:
            if self.observer is not None:
                observation = observe_process_identity(
                    self.process.pid,
                    observed_at_ns=time.time_ns(),
                )
                if observation.state != "running" or observation.process_start_token is None:
                    raise ModelProviderError(
                        "cli_identity_failed",
                        "native CLI process identity could not be observed",
                    )
                self.process_start_token = observation.process_start_token
                # Registration may commit before its callback fails. Report the
                # exact child's stop only after the cleanup below proves exit.
                self.bound = True
                self.observer.process_started(
                    pid=self.process.pid,
                    process_start_token=self.process_start_token,
                    started_at_ns=observation.observed_at_ns,
                )
            return self
        except BaseException as error:
            self.stop_reason = "native_cli_identity_failed"
            self.__exit__(type(error), error, error.__traceback__)
            raise

    def __exit__(self, error_type: Any, error: Any, traceback: Any) -> bool:
        del error_type, traceback
        cleanup_failed = False
        try:
            _terminate_process_tree(self.process)
        except BaseException:
            cleanup_failed = True
        # Keep the POSIX leader unreaped through group signalling and pipe drain.
        # Never close a buffered pipe while its worker may hold the pipe lock.
        join_deadline = time.monotonic() + 3
        for worker in self.pipe_threads:
            try:
                worker.join(timeout=max(0, join_deadline - time.monotonic()))
            except BaseException:
                cleanup_failed = True
        threads_stopped = all(not worker.is_alive() for worker in self.pipe_threads)
        if not threads_stopped:
            cleanup_failed = True
        else:
            for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
                    except BaseException:
                        cleanup_failed = True
        if threads_stopped:
            try:
                self.process.wait(timeout=3)
            except BaseException:
                cleanup_failed = True
        else:
            # Retain the POSIX PID reservation if pipe retirement failed.
            cleanup_failed = True
        if self.process.returncode is None:
            cleanup_failed = True
        if self.stop_reason == "native_cli_provider_failed" and type(self.process.returncode) is int                 and _exit_signal(self.process.returncode) is None:
            # Review round (7): the CLI printed its failed turn and exited by itself (a plain exit code) before AR's
            # signal reached it: nobody stopped it. A record only.
            self.stop_reason = "native_cli_exited"
        if not cleanup_failed and self.bound and self.observer is not None and self.process_start_token is not None:
            try:
                self.observer.process_stopped(
                    pid=self.process.pid,
                    process_start_token=self.process_start_token,
                    stopped_at_ns=time.time_ns(),
                    reason=self.stop_reason,
                )
            except BaseException:
                cleanup_failed = True
        if cleanup_failed:
            if error is None or isinstance(error, Exception):
                raise ModelProviderCleanupError("cli_cleanup_failed", error) from error
            if hasattr(error, "add_note"):
                error.add_note("native CLI cleanup could not be confirmed")
        return False


def _run_bounded_process(
    command: Sequence[str],
    *,
    stdin_bytes: bytes,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    cancellation: CancellationSignal | None,
    process_observer: NativeProcessObserver | None = None,
    on_stdout_line: Callable[[bytes], None] | None = None,
    on_start_retry: Callable[[str, int, int, float], None] | None = None,
    contain_process_tree: bool = False,
    watch: CallWatch | None = None,
    sandbox: Any = None,
    rolling_output: bool = False,
    hold_stdin: threading.Event | None = None,
    startup_times: dict[str, int] | None = None,
) -> _CapturedProcess:
    """`sandbox` (Source291, a cli_job_sandbox.JobSandbox) replaces the open `--bind / /` containment with the job's
    own mounts, user, network and environment. `rolling_output` keeps the newest output only, for a long job whose
    stream outgrows the one-call bound; an over-long line is dropped and marked, never fatal. `hold_stdin` (Source334a)
    keeps stdin open after the write until it is set, the child exits or the run ends."""
    deadline = time.monotonic() + timeout_seconds

    def check_budget() -> None:
        if _cancelled(cancellation):
            raise ModelExecutionCancelled()
        if time.monotonic() >= deadline:
            raise ModelProviderError("timeout", "native CLI execution timed out")

    check_budget()
    if type(contain_process_tree) is not bool:
        raise TypeError("contain_process_tree must be boolean")
    if sandbox is not None and not contain_process_tree:
        raise ModelProviderError("cli_start_failed", "A job sandbox needs process containment")
    if rolling_output and on_stdout_line is None:
        raise ValueError("rolling output needs a line consumer")  # Lines leave only after delivery.
    if contain_process_tree:
        bwrap = Path("/usr/bin/bwrap")
        from .cli_job_sandbox import job_program, system_python
        gate = job_program("native_cli_launch.py")
        if (sys.platform != "linux" or not bwrap.is_file() or not os.access(bwrap, os.X_OK)
                or gate.is_symlink() or not gate.is_file()):
            raise ModelProviderError("cli_start_failed", "Required CLI process containment is unavailable")
        if sandbox is not None:
            # Source291: the job's copy, its private home and the proxy socket only; no capabilities.
            # sw21: the gate (standard library only) runs on the image's own interpreter; under a wrapped start
            # sys.executable is the environment's launcher, which the job's sandbox does not bind.
            python = system_python()
            if python is None:
                raise ModelProviderError("cli_start_failed", "The Linux job sandbox has no system Python")
            command = [*sandbox.bwrap_prefix(), python, "-I", "-B", str(gate), *sandbox.gate_arguments(),
                       *command]
            environment = sandbox.environment()
            cwd = sandbox.copy
        else:
            # Brain mode (AR's tools through MCP, which reads AR's state): unchanged until Phase 3.
            # Retain bwrap's default capabilities inside the new user namespace:
            # the CLI may need to create its own, more restrictive nested sandbox.
            command = [str(bwrap), "--unshare-user", "--unshare-pid", "--die-with-parent",
                       "--bind", "/", "/", "--proc", "/proc", "--dev-bind", "/dev", "/dev",
                       "--", sys.executable, "-I", "-B", str(gate), *command]
        # Written only after _NativeProcessLifecycle enters and ownership is saved.
        stdin_bytes = b"\x01" + stdin_bytes
    creationflags = 0
    start_new_session = os.name == "posix"
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    started_at_ns = time.time_ns()
    started_monotonic_ns = time.monotonic_ns()
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        check_budget()
        try:
            process = subprocess.Popen(
                list(command),
                cwd=cwd,
                env=dict(environment),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                start_new_session=start_new_session,
                creationflags=creationflags,
            )
        except OSError as exc:
            if exc.errno == errno.EAGAIN and attempt < max_attempts:
                delay = 0.2 * attempt
                if on_start_retry is not None:
                    on_start_retry("scheduled", attempt + 1, max_attempts, delay)
                retry_at = time.monotonic() + delay
                while True:
                    check_budget()
                    remaining = retry_at - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(0.05, remaining, max(0, deadline - time.monotonic())))
                continue
            code = (
                "cli_not_found" if exc.errno == errno.ENOENT
                else "cli_permission_denied" if exc.errno in (errno.EACCES, errno.EPERM)
                else "cli_start_busy" if exc.errno == errno.EAGAIN
                else "cli_start_failed"
            )
            message = {
                "cli_not_found": "Model CLI installation was not found",
                "cli_permission_denied": "Access to the model CLI was denied",
                "cli_start_busy": "System remained busy after three model CLI launch attempts",
                "cli_start_failed": "Model CLI could not be started",
            }[code]
            # The errno name says why (auditor's batched list); the path and text stay out.
            name = errno.errorcode.get(exc.errno or 0)
            failure = ModelProviderError(code, f"{message} ({name})" if name else message)
            failure.os_errno = exc.errno
            raise failure from None
        except ValueError:
            raise ModelProviderError(
                "cli_start_failed", "native CLI process could not be started"
            ) from None
        if startup_times is not None:
            startup_times["sandbox_spawned"] = time.monotonic_ns()
        break
    bind = getattr(watch, "bind_process", None)
    if bind is not None:
        bind(process.pid)  # Source291: the job watch reads the job's processes from here.
    # The launch loop above retries only a failed start. One process is read once, below,
    # so no earlier attempt's value can be reported.
    child_cpu_ms = None
    lifecycle = _NativeProcessLifecycle(
        process,
        process_observer,
        started_at_ns=started_at_ns,
    )
    terminal_failure = None
    timed_out_error = None
    try:
        with lifecycle:
            check_budget()
            if process.stdin is None or process.stdout is None or process.stderr is None:
                lifecycle.stop_reason = "native_cli_pipe_setup_failed"
                raise ModelProviderError(
                    "cli_start_failed", "native CLI pipes are unavailable"
                )
            stdout = _PipeCapture(MAX_NATIVE_CLI_STDOUT_BYTES, lines=True, rolling=rolling_output)
            stderr = _PipeCapture(MAX_NATIVE_CLI_STDERR_BYTES, rolling=rolling_output)
            pipe_failed = threading.Event()
            run_over = threading.Event()  # Source334a: ends a held stdin.

            def read_output(capture: _PipeCapture, pipe: Any) -> None:
                try:
                    capture.read(pipe)
                except BaseException:
                    pipe_failed.set()

            def write_input() -> None:
                try:
                    process.stdin.write(stdin_bytes)
                    if startup_times is not None:
                        process.stdin.flush()
                        startup_times["stdin_written"] = time.monotonic_ns()
                    if hold_stdin is not None:
                        process.stdin.flush()
                        while not hold_stdin.wait(0.05) and not run_over.is_set():
                            pass
                except (BrokenPipeError, OSError):
                    pass
                except BaseException:
                    pipe_failed.set()
                finally:
                    try:
                        process.stdin.close()
                        if startup_times is not None:
                            startup_times["stdin_closed"] = time.monotonic_ns()
                    except (BrokenPipeError, OSError):
                        pass
                    except BaseException:
                        pipe_failed.set()

            workers = (
                threading.Thread(
                    target=read_output, args=(stdout, process.stdout),
                    name=f"ar-native-cli-{process.pid}-stdout", daemon=True,
                ),
                threading.Thread(
                    target=read_output, args=(stderr, process.stderr),
                    name=f"ar-native-cli-{process.pid}-stderr", daemon=True,
                ),
                threading.Thread(
                    target=write_input,
                    name=f"ar-native-cli-{process.pid}-stdin", daemon=True,
                ),
            )
            for worker in workers:
                worker.start()
                lifecycle.pipe_threads.append(worker)
            def publish_lines() -> None:
                if on_stdout_line is None:
                    return
                # Readers only append; the existing output byte bound also bounds
                # this preview. Delivery stays on the owner thread, never a pipe reader.
                for raw_line, _observed_at in stdout.take_new():
                    on_stdout_line(raw_line)

            def check_running() -> None:
                if _cancelled(cancellation):
                    lifecycle.stop_reason = "native_cli_cancelled"
                    try:  # Review round (8): which cancel it was, for the row's limit. A record only.
                        from .model_cancellation import cancellation_cause
                        lifecycle.cancel_cause = cancellation_cause(cancellation)
                    except Exception:
                        pass
                    raise ModelExecutionCancelled()
                if watch.past_backstop(deadline) if watch is not None else time.monotonic() >= deadline:
                    lifecycle.stop_reason = "native_cli_timeout"
                    raise ModelProviderError("timeout", "native CLI execution timed out")
                if watch is not None:
                    try:
                        watch.check()
                    except ModelProviderError as error:
                        lifecycle.stop_reason = ("native_cli_timeout" if error.code == "timeout"
                                                 else "native_cli_watch_stopped")
                        raise
                if stdout.overflow.is_set() or stderr.overflow.is_set():
                    lifecycle.stop_reason = "native_cli_output_limit"
                    raise ModelProviderError(
                        "response_too_large", "native CLI output exceeded its bounded limit"
                    )
                if pipe_failed.is_set():
                    lifecycle.stop_reason = "native_cli_pipe_failed"
                    raise ModelProviderError("cli_io_failed", "native CLI pipe delivery failed")

            try:
                check_running()
                if attempt > 1 and on_start_retry is not None:
                    on_start_retry("started", attempt, max_attempts, 0.0)
                while True:
                    check_running()
                    publish_lines()
                    check_running()
                    observed_returncode = _observe_owned_child_exit(process)
                    if observed_returncode is not None:
                        run_over.set()
                    if observed_returncode is not None and (
                        observed_returncode != 0 or all(not worker.is_alive() for worker in workers)
                    ):
                        # Still an unreaped zombie here, so its counters are readable. A
                        # Windows CLI behind WSL interop would measure only the shim.
                        child_cpu_ms = _zombie_cpu_ms(process.pid) if contain_process_tree else None
                        break
                    time.sleep(0.01)
                for worker in workers:
                    worker.join(timeout=0)
                publish_lines()
                check_running()
            except _NativeCliTerminalFailure as error:
                terminal_failure = error
                # Review round (7): AR ends the process for the failed turn; the lifecycle's close keeps this stop only
                # when a signal ended it (a CLI that exited by itself after its line was stopped by nobody).
                lifecycle.stop_reason = "native_cli_provider_failed"
            except BaseException as error:
                if lifecycle.stop_reason == "native_cli_exited":
                    lifecycle.stop_reason = "native_cli_execution_failed"
                if isinstance(error, ModelProviderError) and (
                        error.code == "timeout" or getattr(error, "watch_reason", None) is not None
                        or (rolling_output and isinstance(error, ModelExecutionCancelled))):
                    # A watch stop keeps the output too, so the record shows the last steps (Source291).
                    # Source317a: so does a cancelled job (its limit, a person's Stop): its record had no tail.
                    timed_out_error = error
                    completed_monotonic_ns = time.monotonic_ns()
                    completed_at_ns = time.time_ns()
                raise
            finally:
                run_over.set()
            completed_monotonic_ns = time.monotonic_ns()
            completed_at_ns = time.time_ns()
    except ModelProviderError as error:
        # Only the original timeout reaches here after confirmed cleanup.
        # Cleanup failures retain their primary error and bypass capture.
        if error is not timed_out_error:
            raise
        terminal_failure = error
    # The lifecycle retires the exact owned process tree and drains its readers
    # before output is frozen, including early terminal failures and nonzero exits.
    captured = _CapturedProcess(
        returncode=process.returncode,
        stdout=bytes(stdout.buffer), stderr=bytes(stderr.buffer),
        stdout_lines=tuple(stdout.lines), started_at_ns=started_at_ns,
        completed_at_ns=completed_at_ns, started_monotonic_ns=started_monotonic_ns,
        completed_monotonic_ns=completed_monotonic_ns, child_cpu_ms=child_cpu_ms,
        stdout_unread=len(stdout.lines) - (stdout.delivered - stdout.lines_released),
        stdout_dropped_untold=stdout._owed,
        stop_reason=lifecycle.stop_reason,
        cancel_cause=lifecycle.cancel_cause,
    )
    if terminal_failure is not None:
        terminal_failure.captured_process = captured
        raise terminal_failure
    return captured


# Housekeeping a CLI does for AR (the Grok conversation delete) runs through the same contained runner, bound here
# once rather than looked up per call: it is not a model call, so whatever stands in for a model call's process
# (a test's fake) never receives it, and a delete queued by one call can't land on another call's stand-in.
_run_housekeeping_process = _run_bounded_process


def _resolve_executable(value: str | Path) -> str:
    text_value = str(value)
    resolved = shutil.which(text_value)
    if resolved is None:
        path = Path(text_value).expanduser().resolve(strict=False)
        if not path.is_file():
            raise ValueError(f"native CLI executable is unavailable: {text_value}")
        resolved = str(path)
    return resolved


def _uses_wsl_windows_interop(executable: str) -> bool:
    """Return whether a Linux process will launch a Windows-native CLI."""

    return (
        os.name == "posix"
        and executable.casefold().endswith(".exe")
        and bool(os.environ.get("WSL_INTEROP") or os.environ.get("WSL_DISTRO_NAME"))
    )


def _wsl_windows_path(path: Path) -> str:
    """Translate one existing WSL path for a Windows child process."""

    try:
        completed = subprocess.run(
            ["wslpath", "-w", str(path)],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ModelProviderError(
            "cli_path_translation_failed",
            "native Windows CLI path translation failed",
        ) from exc
    if completed.returncode != 0:
        raise ModelProviderError(
            "cli_path_translation_failed",
            "native Windows CLI path translation failed",
            process_returncode=completed.returncode,
        )
    try:
        translated = completed.stdout.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError as exc:
        raise ModelProviderError(
            "cli_path_translation_failed",
            "native Windows CLI path translation was not UTF-8",
        ) from exc
    if not translated or "\x00" in translated or len(translated) > 32_767:
        raise ModelProviderError(
            "cli_path_translation_failed",
            "native Windows CLI path translation was invalid",
        )
    # Forward slashes survive WSL's Windows command-line interop unchanged and
    # are accepted by Windows filesystem APIs for drive and UNC paths.
    return translated.replace("\\", "/")


def _native_cli_path_argument(executable: str, path: Path) -> str:
    if _uses_wsl_windows_interop(executable):
        return _wsl_windows_path(path)
    return str(path)


def _grok_tool_response_schema(request: ModelRequest, *, fixed_fields: bool = False,
                              encoded_arguments: bool = False) -> str | None:
    """Codex encodes argument objects as strings; Grok retains its object wire."""
    if not request.tools:
        return None
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "type": {"type": "string", "enum": ["assistant", "tool_calls"]},
            "content": {"type": "string", "minLength": 0 if fixed_fields else 1},
            "calls": {
                "type": "array",
                "maxItems": MAX_MODEL_TOOL_CALLS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "call_id": {"type": "string", "minLength": 1},
                        "name": {
                            "type": "string",
                            "enum": [tool.name for tool in request.tools],
                        },
                        "arguments": {"type": "string" if encoded_arguments else "object"},
                    },
                    "required": ["call_id", "name", "arguments"],
                },
            },
        },
        "required": ["type", "content", "calls"] if fixed_fields else ["type"],
    }
    encoded = json.dumps(schema, separators=(",", ":"), ensure_ascii=True)
    if len(encoded.encode("utf-8")) > 16 * 1024:
        raise ModelProviderError(
            "request_too_large", ("Codex" if encoded_arguments else "Grok") + " tool-response schema exceeds limit"
        )
    return encoded


def _workspace(path: str | Path, name: str, *, pending=False) -> Path:
    if pending and not Path(path).exists():
        return Path(path).expanduser().resolve(strict=False)
    resolved = Path(path).expanduser().resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError(f"{name} must be a directory")
    return resolved


def _grok_mcp_config_bytes(executable: str, *, enabled: bool) -> bytes:
    if type(enabled) is not bool:
        raise TypeError("Grok MCP enabled must be a boolean")
    return (
        "[mcp_servers.agent_rocko]\n"
        f"command = {json.dumps(executable, ensure_ascii=True)}\n"
        "args = []\n"
        f"enabled = {'true' if enabled else 'false'}\n"
    ).encode("utf-8")


def _environment(overrides: Mapping[str, str] | None) -> dict[str, str]:
    result = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in _SAFE_INHERITED_ENVIRONMENT
        or name.upper().startswith("LC_")
    }
    result["NO_COLOR"] = "1"
    if overrides is None:
        return result
    if not isinstance(overrides, Mapping):
        raise TypeError("environment overrides must be a mapping")
    for name, value in overrides.items():
        if not isinstance(name, str) or not name or not isinstance(value, str):
            raise ValueError("environment overrides must contain text keys and values")
        result[name] = value
    return result


# Source239: joins the header and the per-message blocks of a block prompt. JSON never leaves this character raw (control
# characters inside strings are always escaped), so splitting on it gives back exactly the blocks.
PROMPT_BLOCK_SEPARATOR = "\x1e"


def _prompt_payload(request: ModelRequest, *, fixed_tool_fields: bool = False,
                    encoded_tool_arguments: bool = False, review_contract: str | None = None,
                    message_blocks: bool = False) -> bytes:
    has_tools = bool(request.tools)
    tool_format = (
        " When a tools array is present, return exactly one JSON object with all three fields: "
        "type, content, calls. Use {\"type\":\"tool_calls\",\"content\":\"\",\"calls\":[{"
        "\"call_id\":\"...\",\"name\":\"exact disclosed name\",\"arguments\":{}}]} "
        "to request tools, or {\"type\":\"assistant\",\"content\":\"...\",\"calls\":[]} to "
        "answer. Tool requests must have empty content and at least one call. "
        "Answers must have nonempty content and no calls."
        if fixed_tool_fields else
        " When a tools array is present, return exactly one JSON object. Use {\"type\":\"tool_calls\",\"calls\":[{"
        "\"call_id\":\"...\",\"name\":\"exact disclosed name\",\"arguments\":{}}]} "
        "to request tools, or {\"type\":\"assistant\",\"content\":\"...\"} to "
        "answer."
    )
    if encoded_tool_arguments:
        tool_format = tool_format.replace('"arguments":{}', '"arguments":"{\\"key\\":\\"value\\"}"')
        tool_format += (
            ' Each call arguments field is a JSON string encoding the argument object '
            'for that exact disclosed tool. The host decodes it and still validates '
            'the original argument schema and authorization before execution.'
        )
    payload = {
        "contract": "agent-rocko.provider-neutral-model-request.v1",
        "instructions": (
            "Process the ordered messages according to their declared roles. System "
            "messages are Agent Rocko's immutable and routed instructions for this "
            "bounded call. Return only the next assistant response. Do not claim tool, "
            "file, network, worker, or verification effects unless the messages contain "
            "a host-observed receipt for them."
            + (
                tool_format + " The disclosed tools array is host-executed through this exact "
                "response JSON, not through the CLI or MCP catalog. Return one tool "
                "request JSON object, then wait for host receipts. No native discovery "
                "is needed for these disclosed application tools. Never call undisclosed "
                "tools or claim a requested tool already ran."
                if has_tools else (
                    " For a JSON request, return only the required JSON object, no type/content wrapper or markdown. "
                    "For a text request, return only the next assistant answer text, no protocol wrapper."
                )
            )
        ),
        "response_contract": (
            ("assistant_or_tool_calls_json_arguments_v1" if encoded_tool_arguments else
             "assistant_or_tool_calls_fixed_fields_v1" if fixed_tool_fields else "assistant_or_tool_calls_v1")
            if has_tools
            else "json_object"
            if request.require_json_object
            else "assistant_text"
        ),
        "messages": [message.as_dict() for message in request.messages],
    }
    if review_contract is not None and review_contract != 'orchestration.v2':
        raise ValueError('unsupported native review contract')
    if review_contract is not None and not has_tools:
        payload['response_contract'] = review_contract
        payload['instructions'] += (
            ' No callable AR application tools are supplied for this review. Evaluate the inline '
            'evidence; do not request tools or output a tool-call object, even if the assignment '
            'mentions a lookup. If the evidence is insufficient, return a rejected review with '
            'an appropriate blocking finding. Return only the required seven-field v2 review object.'
        )
    if has_tools:
        payload["tools"] = [item.as_dict() for item in request.tools]
        if request.require_json_object:
            payload["assistant_content_format"] = "json_object"
            payload["instructions"] += (
                " The final answer must keep the outer assistant envelope described "
                "above. Its content string must contain the required strict JSON "
                "object serialized as text, with quotes escaped for that string. "
                "Do not return the application JSON object at the top level or as "
                "an object-valued content field. Tool-call replies keep their "
                "existing format."
            )
    def dumps(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    if message_blocks:
        # Source239: the header, then one block per message. A request is then a byte prefix of the next longer one,
        # ending at a block boundary, which is where a provider's prompt cache can match it.
        messages = payload.pop("messages")
        payload["message_framing"] = "one_json_message_per_following_line"
        payload["instructions"] += " The ordered messages follow this object, one JSON object per line."
        encoded = PROMPT_BLOCK_SEPARATOR.join([dumps(payload)] + ["\n" + dumps(item) for item in messages]).encode("utf-8")
    else:
        encoded = dumps(payload).encode("utf-8")
    if len(encoded) > MAX_MODEL_REQUEST_BYTES:
        raise ModelProviderError("request_too_large", "native CLI request exceeds limit")
    return encoded


def _mapping_text(value: Any, *, depth: int = 0) -> str:
    return _mapping_text_source(value, depth=depth)[0]


def _mapping_text_source(value: Any, *, depth: int = 0) -> tuple[str, str | None]:
    """Preserve existing selection exactly while identifying its fixed field path."""
    if depth > 4 or not isinstance(value, Mapping):
        return "", None
    for name in ("text", "content", "final_response"):
        candidate = value.get(name)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip(), name
        if isinstance(candidate, list):
            pieces = []
            for block in candidate:
                if isinstance(block, Mapping):
                    text_value = block.get("text") or block.get("content")
                    if isinstance(text_value, str) and text_value:
                        pieces.append(text_value)
            if pieces:
                return "".join(pieces).strip(), name + "[]"
    for name in ("result", "response", "message", "item"):
        candidate = value.get(name)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip(), name
        text_value, path = _mapping_text_source(candidate, depth=depth + 1)
        if text_value:
            return text_value, name + "." + path
    return "", None


def _nested_mapping(value: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    candidate = value.get(name)
    return candidate if isinstance(candidate, Mapping) else None


def _usage_from_mapping(value: Mapping[str, Any] | None) -> ModelUsage | None:
    if value is None:
        return None

    def number(*names: str) -> int:
        for name in names:
            candidate = value.get(name)
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                return max(0, candidate)
        return 0

    prompt = number("input_tokens", "inputTokens", "prompt_tokens", "promptTokens")
    completion = number(
        "output_tokens", "outputTokens", "completion_tokens", "completionTokens"
    )
    total = number("total_tokens", "totalTokens")
    if not any((prompt, completion, total)):
        return None
    return ModelUsage(prompt, completion, max(total, prompt + completion))


def model_usage_main(value: Any) -> str | None:
    """The answering model in a CLI's per-model usage map (Grok's `modelUsage` on its `end` line, keyed by model):
    the entry with the most output tokens, then the most calls, as background helpers produce little. None when the
    map names no model. Source297 (auditor 081500): Grok reports the model it used here, and only here."""
    if not isinstance(value, Mapping):
        return None

    def weight(row: tuple[str, Any]) -> tuple[int, int]:
        numbers = row[1] if isinstance(row[1], Mapping) else {}

        def number(*names: str) -> int:
            for name in names:
                candidate = numbers.get(name)
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    return candidate
            return 0
        return (number("outputTokens", "output_tokens", "completionTokens", "completion_tokens"),
                number("calls", "requests", "requestCount", "turns"))

    rows = [(name.strip(), numbers) for name, numbers in list(value.items())[:32]
            if isinstance(name, str) and name.strip() and len(name) <= 256]
    return max(rows, key=weight)[0] if rows else None


def _model_from_mapping(value: Mapping[str, Any], requested: str) -> str:
    for name in ("model", "model_id", "modelId"):
        candidate = value.get(name)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    for name in ("modelUsage", "model_usage"):
        found = model_usage_main(value.get(name))
        if found is not None:
            return found
    for name in ("result", "response", "message", "item"):
        candidate = _nested_mapping(value, name)
        if candidate is not None:
            observed = _model_from_mapping(candidate, requested)
            if observed != requested:
                return observed
    return requested


def _finish_from_mapping(value: Mapping[str, Any], *, depth: int = 0) -> str:
    for name in ("finish_reason", "stop_reason", "stopReason", "status"):
        candidate = value.get(name)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()[:128]
    if depth < 4:
        for name in ("result", "response", "message", "item"):
            candidate = _nested_mapping(value, name)
            if candidate is not None:
                nested = _finish_from_mapping(candidate, depth=depth + 1)
                if nested != "stop":
                    return nested
    return "stop"


@dataclass(frozen=True)
class _ParsedCliResult:
    content: str
    observed_model: str
    finish_reason: str
    usage: ModelUsage | None
    content_observed_monotonic_ns: int
    cache_usage: Mapping[str, int] | None = None
    terminal_usage: Mapping[str, Any] | None = None
    output_timing_basis: str = "process_completion"
    source_field: str | None = None
    document_keys: tuple[str, ...] = ()
    provider_observation: Mapping[str, Any] | None = None


def _terminal_usage_observation(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """Bounded flat numeric projection; never infer missing or nested counters."""
    counters = {}
    eligible = 0
    ignored = 0
    for key, count in (() if value is None else value.items()):
        if (not isinstance(key, str)
                or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key) is None
                or type(count) is not int or not 0 <= count <= 2**63 - 1):
            ignored += 1
            continue
        eligible += 1
        if len(counters) < 16:
            counters[key] = count
    return {
        "available": value is not None,
        "basis": "provider_reported_terminal_usage",
        "selection": "first_16_valid_flat_integer_fields",
        "counters": counters,
        "ignored_field_count": ignored,
        "omitted_valid_field_count": eligible - len(counters),
    }


def _codex_cache_usage(value: Mapping[str, Any] | None) -> dict[str, int] | None:
    """Optional terminal counters, never a billing or cache-performance estimate."""
    if value is None:
        return None
    counts = {key: value.get(key) for key in ("input_tokens", "cached_input_tokens")}
    if any(type(count) is not int or not 0 <= count <= 2**63 - 1 for count in counts.values()):
        return None
    if counts["cached_input_tokens"] > counts["input_tokens"]:
        return None
    return counts


def _grok_usage(value: Mapping[str, Any] | None) -> tuple[ModelUsage | None, dict[str, int] | None]:
    """Normalize Grok's separately reported cache reads only when totals reconcile."""
    fallback = _usage_from_mapping(value)
    if value is None or "cache_read_input_tokens" not in value:
        return fallback, None
    # A separately normalized prompt or alternative alias makes the basis ambiguous.
    if any(key in value for key in ("prompt_tokens", "promptTokens", "inputTokens", "outputTokens", "completion_tokens", "completionTokens", "totalTokens")):
        return fallback, None
    required = ("input_tokens", "cache_read_input_tokens", "output_tokens", "total_tokens")
    counts = {key: value.get(key) for key in required}
    counts["cache_creation_input_tokens"] = value.get("cache_creation_input_tokens", 0)
    if "reasoning_tokens" in value:
        counts["reasoning_tokens"] = value["reasoning_tokens"]
    if any(type(n) is not int or not 0 <= n <= 2**63 - 1 for n in counts.values()):
        return fallback, None
    prompt = counts["input_tokens"] + counts["cache_read_input_tokens"] + counts["cache_creation_input_tokens"]
    output = counts["output_tokens"]
    if (prompt > 2**63 - 1 or prompt + output != counts["total_tokens"]
            or counts.get("reasoning_tokens", 0) > output):
        return fallback, None
    return ModelUsage(prompt, output, counts["total_tokens"]), {
        "input_tokens": prompt, "cached_input_tokens": counts["cache_read_input_tokens"]
    }


def _normalized_native_tool_response(
    parsed: _ParsedCliResult,
    request: ModelRequest,
    *,
    fixed_fields: bool = False,
    encoded_tool_arguments: bool = False,
) -> tuple[str, str, tuple[ModelToolCall, ...]]:
    if not request.tools:
        if parsed.finish_reason == "length":
            return parsed.content, parsed.finish_reason, ()
        if parsed.finish_reason not in {"stop", "end_turn", "completed"}:
            raise ModelProviderError(
                "invalid_response", "native CLI assistant response did not finish successfully"
            )
        if request.require_json_object:
            try:
                required = loads_bounded_json(
                    parsed.content.encode("utf-8"), max_bytes=MAX_MODEL_REQUEST_BYTES,
                )
            except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
                raise ModelProviderError(
                    "invalid_json_output", "native CLI assistant content is not strict JSON",
                ) from exc
            if not isinstance(required, Mapping):
                raise ModelProviderError(
                    "invalid_json_output", "native CLI assistant content must be a JSON object",
                )
        return parsed.content, parsed.finish_reason, ()
    # Retain the observed partial response for the durable output-budget guard.
    # A valid JSON prefix is not evidence that a limited exchange completed.
    if parsed.finish_reason == "length":
        return parsed.content, parsed.finish_reason, ()
    if parsed.finish_reason not in {"stop", "end_turn", "completed"}:
        raise ModelProviderError(
            "invalid_response", "native CLI tool response did not finish successfully"
        )
    try:
        value = loads_bounded_json(
            parsed.content.encode("utf-8"),
            max_bytes=MAX_MODEL_REQUEST_BYTES,
        )
    except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
        error = ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool response is not strict JSON",
        )
        try:
            error.response_shape = rejected_json_observation(
                parsed.content, json_failure="not_strict",
                source_field=parsed.source_field, document_keys=parsed.document_keys,
            )
        except Exception:
            pass  # Optional diagnostics never replace the original rejection.
        raise error from exc
    if not isinstance(value, Mapping) or value.get("type") not in {
        "assistant",
        "tool_calls",
    }:
        raise ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool response has an unsupported type",
        )
    if encoded_tool_arguments and set(value) == {"type", "content", "calls"}:
        # Codex's constrained wire object has fixed fields. Retain the original
        # two-field object form for saved responses, without repairing prose.
        if value["type"] == "assistant" and value["calls"] == []:
            value = {"type": "assistant", "content": value["content"]}
        elif value["type"] == "tool_calls" and value["content"] == "":
            value = {"type": "tool_calls", "calls": value["calls"]}
        else:
            raise ModelProviderError("invalid_tool_protocol",
                                     "Codex response has contradictory active fields")
    if fixed_fields:
        # Grok's wire schema requires one fixed object. Remove only its declared
        # empty inactive field; never guess intent or discard contradictory work.
        # Keep parsed.content intact for raw response fingerprints and failures.
        if set(value) != {"type", "content", "calls"}:
            raise ModelProviderError(
                "invalid_tool_protocol", "Grok response requires exactly type, content and calls"
            )
        if value["type"] == "assistant":
            if value["calls"] != []:
                raise ModelProviderError(
                    "invalid_tool_protocol", "Grok assistant response must have an empty calls array"
                )
            value = {"type": "assistant", "content": value["content"]}
        else:
            if value["content"] != "":
                raise ModelProviderError(
                    "invalid_tool_protocol", "Grok tool-call response must have empty content"
                )
            value = {"type": "tool_calls", "calls": value["calls"]}
    if value["type"] == "assistant":
        if set(value) != {"type", "content"}:
            raise ModelProviderError(
                "invalid_tool_protocol",
                "native CLI assistant response has incorrect fields",
            )
        content = value["content"]
        if not isinstance(content, str) or not content:
            raise ModelProviderError(
                "invalid_tool_protocol",
                "native CLI assistant response content is invalid",
            )
        if request.require_json_object:
            try:
                required = loads_bounded_json(
                    content.encode("utf-8"),
                    max_bytes=MAX_MODEL_REQUEST_BYTES,
                )
            except (BoundedJsonError, UnicodeError, json.JSONDecodeError) as exc:
                raise ModelProviderError(
                    "invalid_json_output",
                    "native CLI assistant content is not strict JSON",
                ) from exc
            if not isinstance(required, Mapping):
                raise ModelProviderError(
                    "invalid_json_output",
                    "native CLI assistant content must be a JSON object",
                )
        return content, "stop", ()
    if set(value) != {"type", "calls"}:
        raise ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool-call response has incorrect fields",
        )
    calls_value = value["calls"]
    if not isinstance(calls_value, Sequence) or isinstance(
        calls_value, (str, bytes, bytearray)
    ):
        raise ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool calls must be an array",
        )
    if not 1 <= len(calls_value) <= MAX_MODEL_TOOL_CALLS:
        raise ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool calls exceed their item limit",
        )
    tools = {item.name: item for item in request.tools}
    calls: list[ModelToolCall] = []
    for item in calls_value:
        if not isinstance(item, Mapping) or set(item) != {
            "call_id",
            "name",
            "arguments",
        }:
            raise ModelProviderError(
                "invalid_tool_protocol",
                "native CLI tool call has incorrect fields",
            )
        if item["name"] not in tools:
            raise ModelProviderError(
                "unauthorized_tool_call",
                "native CLI requested a tool outside the exact catalog" + named_tool(item["name"]),
            )
        try:
            call = dict(item)
            if encoded_tool_arguments and isinstance(call["arguments"], str):
                call["arguments"] = loads_bounded_json(
                    call["arguments"].encode("utf-8"), max_bytes=MAX_MODEL_REQUEST_BYTES,
                )
            call["arguments"] = tidy_arguments(tools[call["name"]], call["arguments"])
            calls.append(ModelToolCall(**call))
        except (TypeError, ValueError, UnicodeError) as exc:
            # Fixed categories help the one bounded format correction without
            # exposing model-generated IDs, argument text or duplicate keys.
            if isinstance(exc, json.JSONDecodeError):
                detail = "arguments contain invalid JSON"
            elif isinstance(exc, UnicodeError):
                detail = "arguments contain invalid text"
            elif isinstance(exc, BoundedJsonError):
                if str(exc) == "durable JSON exceeds max_bytes":
                    detail = "arguments exceed their byte limit"
                elif str(exc).startswith("non-standard JSON constant:"):
                    detail = "arguments must be finite JSON"
                else:
                    detail = "arguments contain ambiguous JSON"
            else:
                detail = {
                    "tool call_id must be a bounded opaque identifier": "call ID is invalid",
                    "model tool arguments must be an object": "arguments must be a JSON object",
                    "model tool arguments exceed their byte limit": "arguments exceed their byte limit",
                    "model tool arguments must be finite JSON": "arguments must be finite JSON",
                    "model tool JSON objects must have string keys": "argument keys must be strings",
                }.get(str(exc), "tool fields failed validation")
            raise ModelProviderError(
                "invalid_tool_protocol",
                "native CLI tool call is invalid: " + detail,
            ) from exc
    if len({item.call_id for item in calls}) != len(calls):
        raise ModelProviderError(
            "invalid_tool_protocol",
            "native CLI tool call identifiers must be unique",
        )
    # CLI call labels are generated inside each stateless JSON response, so a
    # later request can legitimately reuse a label while correcting arguments.
    # Scope them at this adapter boundary. Same-request re-observation stays
    # stable; duplicate labels within one response were rejected above.
    scoped = tuple(ModelToolCall(
        call_id="cli-call-" + hashlib.sha256(json.dumps(
            [request.request_id, item.call_id], ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest(),
        # Export nested immutable arguments back to ordinary JSON containers.
        name=item.name, arguments=item.as_dict()["arguments"],
    ) for item in calls)
    return "", "tool_calls", scoped


def _codex_result(process: _CapturedProcess, requested: str) -> _ParsedCliResult:
    content = ""
    observed_model = requested
    finish_reason = "stop"
    usage = None
    cache_usage = None
    terminal_usage = None
    output_timing_basis = "process_completion"
    content_at = process.completed_monotonic_ns
    parsed_any = False
    turn_completed = False
    reported_error = False
    for raw_line, observed_at in process.stdout_lines:
        line = raw_line.strip()
        if not line:
            continue
        try:
            document = loads_bounded_json(line, max_bytes=MAX_NATIVE_CLI_LINE_BYTES)
        except (BoundedJsonError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelProviderError(
                "invalid_response", "Codex CLI returned invalid JSONL"
            ) from exc
        if not isinstance(document, Mapping):
            raise ModelProviderError(
                "invalid_response", "Codex CLI event must be an object"
            )
        parsed_any = True
        event_type = str(document.get("type") or "")
        if event_type == "turn.failed" or (event_type == "error" and turn_completed):
            raise ModelProviderError(
                "provider_failed", "Codex CLI reported a failed execution"
            )
        if event_type == "error":
            # Codex reports recoverable transport errors before retry/fallback.
            # Require a fresh completed answer after the last such event and a
            # successful terminal turn; never accept earlier partial work.
            reported_error = True
            content = ""
            continue
        if turn_completed and (
            event_type.startswith(("turn.", "item.")) or event_type == "thread.started"
        ):
            raise ModelProviderError(
                "invalid_response", "Codex CLI returned work after its completed turn"
            )
        item = _nested_mapping(document, "item")
        if (
            event_type == "item.completed"
            and item is not None
            and item.get("type") == "agent_message"
        ):
            candidate = item.get("text")
            if isinstance(candidate, str) and candidate:
                content = candidate
                content_at = observed_at
                output_timing_basis = "completed_agent_message"
        candidate_usage = _usage_from_mapping(_nested_mapping(document, "usage"))
        if candidate_usage is not None:
            usage = candidate_usage
        observed_model = _model_from_mapping(document, observed_model)
        if event_type == "turn.completed":
            turn_completed = True
            terminal_usage = _nested_mapping(document, "usage")
            cache_usage = _codex_cache_usage(terminal_usage)
            finish_reason = _finish_from_mapping(document)
            if finish_reason in {"failed", "error"}:
                raise ModelProviderError(
                    "provider_failed", "Codex CLI reported a failed execution"
                )
            if finish_reason in {"cancelled", "canceled"}:
                raise ModelProviderError(
                    "provider_cancelled", "Codex CLI reported cancellation without a caller cancellation"
                )
    if not parsed_any:
        raise ModelProviderError("invalid_response", "Codex CLI returned no JSONL events")
    if not turn_completed:
        if reported_error:
            raise ModelProviderError("provider_failed", "Codex CLI failed without a completed turn")
        raise ModelProviderError("invalid_response", "Codex CLI returned no completed turn")
    if not content and finish_reason != "length":
        raise ModelProviderError(
            "provider_failed" if reported_error else "invalid_response",
            "Codex CLI returned no completed assistant message after its last error"
            if reported_error else "Codex CLI returned no assistant message",
        )
    return _ParsedCliResult(
        content,
        observed_model,
        finish_reason,
        usage,
        content_at,
        cache_usage,
        terminal_usage,
        output_timing_basis,
    )


_GROK_STREAM_LINES = frozenset({"available_commands", "thought", "text", "usage", "end"})
# Source292: any of these means Grok is streaming typed lines, so a later untyped line is not its end.
_GROK_TYPED_LINES = _GROK_STREAM_LINES | {"tool_call", "tool_call_update"}
# AR owns every tool a model uses. Grok's own only cost tokens, about 9,000 a call, and a call that tries one
# ends `cancelled`. An empty `--tools=` removes nothing, so they're named.
GROK_BUILT_IN_TOOLS = (
    "run_terminal_command", "read_file", "search_replace", "list_dir", "grep", "kill_command_or_subagent",
    "todo_write", "get_command_or_subagent_output", "scheduler_create", "scheduler_delete", "scheduler_list",
    "monitor", "search_tool", "use_tool", "workflow", "enter_plan_mode", "exit_plan_mode", "ask_user_question",
    "send_feedback", "image_gen", "image_edit", "image_to_video", "reference_to_video", "write",
    # Other names the installed CLI answers to (its alias table). In plan mode a tool left under any one of them stays
    # visible and is only gated, and a denied shell run ends the whole CLI turn as cancelled.
    "bash", "kill_terminal_command", "get_terminal_command_output", "hashline_read", "hashline_edit", "hashline_grep",
    "Write", "LS", "lsp", "WebSearch", "web_search", "web_fetch", "TodoWrite", "skill", "Agent", "spawn_subagent",
)
# Older alias names Grok CLI 1.0.97+ no longer knows: naming them in --disallowed-tools prints a warning on every call
# ("name no tool, so they remove nothing"), so argv leaves them out. A stream line naming one is still refused.
GROK_RETIRED_TOOL_NAMES = (
    "Bash", "PowerShell", "BashOutput", "BashOutputTool", "KillShell", "TaskOutput", "AgentOutputTool", "MultiEdit",
    "NotebookEdit", "LSP", "DeployApp", "AskUserQuestion", "Skill", "ToolSearch", "EnterPlanMode", "ExitPlanMode",
    "CronCreate", "CronDelete",
)
# Every Grok tool name a runtime tool_call line is checked against (cli_job_runner's stream boundary).
GROK_STREAM_BLOCKLIST = frozenset(GROK_BUILT_IN_TOOLS + GROK_RETIRED_TOOL_NAMES)


def _grok_usage_lines(stdout: bytes) -> dict[str, Any]:
    """Input tokens of each usage line in a Grok stream, at most 16. More than one means the CLI ran more than one turn."""
    found = []
    for raw in stdout.splitlines():
        if b'"usage"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(row, Mapping) and row.get("type") == "usage" and isinstance(row.get("usage"), Mapping):
            value = row["usage"].get("input_tokens", row["usage"].get("prompt_tokens"))
            found.append(value if type(value) is int else None)
    return {"count": len(found), "input_tokens": found[:16]}


def _grok_stream_document(stdout: bytes) -> Mapping[str, Any]:
    """`streaming-json` sends thought, text and usage lines, then `end`. Rebuild the one document."""
    try:
        whole = loads_bounded_json(stdout.strip(), max_bytes=MAX_NATIVE_CLI_STDOUT_BYTES)
    except (BoundedJsonError, UnicodeDecodeError, json.JSONDecodeError):
        whole = None
    if isinstance(whole, Mapping) and whole.get("type") not in _GROK_STREAM_LINES:
        return whole  # One whole document, as an older CLI sends. Its `type` can be any label.
    text, usage, end, seen = [], None, None, False
    for raw in stdout.splitlines():
        if not raw.strip():
            continue
        try:
            row = loads_bounded_json(raw, max_bytes=MAX_NATIVE_CLI_LINE_BYTES)
        except (BoundedJsonError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelProviderError("invalid_response", "Grok CLI returned invalid JSON") from exc
        if not isinstance(row, Mapping):
            continue
        seen = seen or row.get("type") in _GROK_STREAM_LINES
        if row.get("type") == "text" and isinstance(row.get("data"), str):
            text.append(row["data"])
        elif row.get("type") == "usage":
            usage = row.get("usage")
        elif row.get("type") == "end":
            end = row
    if end is None and seen:
        raise ModelProviderError("truncated_response", "Grok CLI stream ended before its last line")
    if end is None:
        raise ModelProviderError("invalid_response", "Grok CLI result must be an object")
    document = {**end, "text": "".join(text)}
    if "usage" not in document and usage is not None:
        document["usage"] = usage
    return document


def _grok_result(process: _CapturedProcess, requested: str) -> _ParsedCliResult:
    document = _grok_stream_document(process.stdout)
    # A schema's parsed answer is the exact one. `text` can differ from it around the JSON.
    structured = document.get("structuredOutput")
    if structured is not None:
        document = {**document, "text": json.dumps(structured, ensure_ascii=False, separators=(",", ":"))}

    # Check finish status for cancellation or failure
    finish_status = _finish_from_mapping(document)
    if finish_status in ("cancelled", "canceled"):
        raise ModelProviderError(
            "provider_cancelled", "Grok CLI reported cancelled without a caller cancellation"
        )
    if finish_status in ("failed", "error"):
        raise ModelProviderError(
            "provider_failed", "Grok CLI reported a failed execution"
        )

    content, source_field = _mapping_text_source(document)
    if not content and finish_status != "length":
        raise ModelProviderError(
            "invalid_response", "Grok CLI returned no assistant message"
        )
    usage_value = _nested_mapping(document, "usage")
    if usage_value is None:
        for name in ("result", "response", "message"):
            nested = _nested_mapping(document, name)
            usage_value = None if nested is None else _nested_mapping(nested, "usage")
            if usage_value is not None:
                break
    content_at = (
        process.stdout_lines[-1][1]
        if process.stdout_lines
        else process.completed_monotonic_ns
    )
    usage, cache_usage = _grok_usage(usage_value)
    return _ParsedCliResult(
        content,
        _model_from_mapping(document, requested),
        finish_status,
        usage,
        content_at,
        cache_usage=cache_usage,
        terminal_usage=usage_value,
        output_timing_basis="final_stdout_line" if process.stdout_lines else "process_completion",
        source_field=source_field,
        document_keys=document_key_labels(document),
    )

@runtime_checkable
class NativeProcessModelExecutor(Protocol):
    """A native adapter or bounded wrapper preserving exact child reporting."""
    process_group_recovery_supported: bool

    def execute_with_process_observer(self, request: ModelRequest, *,
        process_observer: NativeProcessObserver, **kwargs) -> ModelExecutionResult: ...


# The runner plans by HTTP size, which can't see this prompt's fixed protocol text. Measured gap: well under this.
PROMPT_TEXT_TOKENS = 1024


# Source315a: the transport name each CLI's learned facts are keyed under (route_limits.limits_key).
ANSWERING_MODEL_TRANSPORTS = {
    "codex": "codex_cli",
    "grok": "grok_cli",
    "claude-sdk": "claude_agent_sdk",
    "antigravity": "antigravity_cli",
}


class NativeCliModelAdapter:
    provider_name: str
    # Native CLI internal tools do not replace AR application services or approvals.
    # AR application tools use the host-mediated response protocol.
    native_tool_owner = False
    effort_sent = "cli-default"  # Source281: the effort this adapter puts on its command line.
    context_tokens = None
    _fixed_tool_response_fields = False
    _encoded_tool_arguments = False
    prompt_blocks = False  # Source239: the Claude adapter sends one block per message (see _prompt_payload).
    login_environment_name = None  # Source273: the variable naming this CLI's login directory, set per class.

    @property
    def limits_scope(self):
        """Source273: the login a learned or reported window belongs to (its directory, resolved), so routes on
        different logins of one CLI learn apart. None without a login directory."""
        name = self.login_environment_name
        value = self.environment.get(name) if name else None
        return os.path.realpath(value) if value else None

    def _answering_model_key(self):
        """Source315a: where this login's last answering model is kept (the state root and the key), or None."""
        root = getattr(self, "managed_cli_state_root", None) or getattr(self, "managed_sdk_state_root", None)
        scope = self.limits_scope
        transport = ANSWERING_MODEL_TRANSPORTS.get(self.provider_name)
        if root is None or scope is None or transport is None:
            return None
        from .route_limits import limits_key
        return root, limits_key(transport, scope, self.route.model)

    @property
    def last_answering_model(self):
        """Source315a: the model this login's CLI last named for the model AR sends, or None. For labels only."""
        try:
            found = self._answering_model_key()
            if found is None:
                return None
            from .route_limits import seen_model
            return seen_model(*found)
        except Exception:  # noqa: BLE001 - a label never fails a call.
            return None

    def note_answering_model(self, model):
        """Source315a: keep the model the CLI named for this call or job. What AR itself sent is not an answer: a
        result that names nothing carries the sent value, and that is not kept. Never fails the call."""
        try:
            if not isinstance(model, str) or not model or model in (self.route.model, CONFIGURED_DEFAULT_MODEL):
                return
            found = self._answering_model_key()
            if found is not None:
                from .route_limits import record_model
                record_model(*found, model)
        except Exception:  # noqa: BLE001 - evidence only.
            pass

    @property
    def process_group_recovery_supported(self) -> bool:
        # A Windows CLI launched through WSL can outlive its Linux interop shim.
        return sys.platform == "linux" and not self.executable.casefold().endswith(".exe")

    def bind_caller(self, capsule_id: str) -> NativeCliModelAdapter:
        """Return a dispatch-local adapter; never change a shared route's identity."""
        if (
            not isinstance(capsule_id, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}", capsule_id) is None
            or capsule_id == "user"
        ):
            raise ValueError("native CLI caller must be an exact capsule identity")
        # Configuration is immutable during execution; only this environment
        # needs a private copy when siblings share one provider route.
        bound = copy.copy(self)
        bound.environment = {**self.environment, "AR_MCP_CALLER_ID": capsule_id}
        return bound

    def bind_mediated(self) -> NativeCliModelAdapter:
        """Keep the host execution boundary even on answer-only tool turns.

        This is dispatch configuration, not model-request content. Derive it
        from the runner on every run, including resumes, without changing old
        request hashes or mutating an adapter shared with native callers.
        """
        bound = copy.copy(self)
        bound._host_mediated = True
        return bound

    def bind_review_contract(self, contract: str) -> NativeCliModelAdapter:
        """Host-selected dispatch guard; never infer a schema from model text."""
        if contract != 'orchestration.v2':
            raise ValueError('unsupported native review contract')
        bound = copy.copy(self)
        bound._review_contract = contract
        return bound

    def _review_schema(self, request: ModelRequest) -> str | None:
        if request.tools or getattr(self, '_review_contract', None) != 'orchestration.v2':
            return None
        from .orchestration_review import workflow_review_schema
        return json.dumps(workflow_review_schema(), sort_keys=True, separators=(',', ':'))

    def _uses_host_tools(self, request: ModelRequest) -> bool:
        return getattr(self, "_host_mediated", False) or bool(request.tools)

    def __init__(
        self,
        route: ModelRoute,
        *,
        executable: str | Path,
        workspace_root: str | Path,
        scratch_root: str | Path,
        timeout_seconds: float,
        environment: Mapping[str, str] | None,
        mcp_executable: str | Path | None = None,
        operation_log: OperationDebugLog | None = None,
        managed_cli_state_root: str | Path | None = None,
    ) -> None:
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be an OperationDebugLog or None")
        self.operation_log = operation_log
        if not isinstance(route, ModelRoute):
            raise TypeError("route must be a ModelRoute")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= timeout_seconds <= 3600
        ):
            raise ValueError("timeout_seconds must be between 1 and 3600")
        self.route = replace(route, native_cli=True)
        self.managed_cli_state_root = managed_cli_state_root
        self.executable = (_resolve_executable(executable) if managed_cli_state_root is None
                           else str(executable))
        managed = managed_cli_state_root is not None or getattr(self, "managed_sdk_state_root", None) is not None
        self.workspace_root = _workspace(workspace_root, "workspace_root", pending=managed)
        self.scratch_root = _workspace(scratch_root, "scratch_root", pending=managed)
        self.timeout_seconds = float(timeout_seconds)
        self.environment = _environment(environment)
        self.mcp_executable = (
            None if mcp_executable is None else _resolve_executable(mcp_executable)
        )

    def _command(self, request: ModelRequest, prompt_path: Path | None) -> list[str]:
        raise NotImplementedError

    def _execution_workspace(self, request: ModelRequest) -> Path:
        return self.workspace_root

    def _parse(self, process: _CapturedProcess) -> _ParsedCliResult:
        raise NotImplementedError

    def _prompt_file(self, prompt: bytes) -> Path | None:
        return None

    def _encode_prompt(self, request: ModelRequest) -> bytes:
        return _prompt_payload(request,
            fixed_tool_fields=self._fixed_tool_response_fields or self._encoded_tool_arguments,
            encoded_tool_arguments=self._encoded_tool_arguments,
            review_contract=getattr(self, '_review_contract', None),
            message_blocks=self.prompt_blocks)

    def _prepared_prompt(self, request: ModelRequest) -> tuple[bytes, bytes | None]:
        return self._encode_prompt(request), None

    def _output_schema(self, request: ModelRequest) -> str | None:
        return None

    def _record_cancelled(self, request: ModelRequest, native_call_id: str, started_ns: int) -> None:
        """A cancelled call held a seat and may have spent quota, so it leaves a row."""
        if self.operation_log is None:
            return
        try:
            self.operation_log.emit(
                level='INFO', event_type='native_cli.cancelled', component='harness.native-cli',
                message='Native CLI call was cancelled before its answer was used',
                correlation={'request_id': request.request_id, 'provider_id': self.route.provider_id},
                details={'provider': self.provider_name, 'model': self.route.model, 'native_call_id': native_call_id,
                         'elapsed_ms': round((time.monotonic_ns() - started_ns) / 1_000_000)},
                outcome='cancelled', durable=False,
            )
        except Exception:
            pass  # A diagnostic row never changes the cancellation.

    def _record_too_large(self, request: ModelRequest, process: _CapturedProcess, content_chars: int,
                          error: BaseException | None = None) -> None:
        """Source338a (B4): a reply over the content limit leaves one row, as other rejected replies do: sizes and the
        exit code, never the reply. The error raised is the same object and text as before, so nothing taken over it
        changes. It can't fail the call. STEP1-G (G-1): a written row marks `error`, the one the call raises."""
        if self.operation_log is None:
            return
        try:
            details = {"code": "response_too_large", "content_chars": content_chars,
                       "limit_chars": MAX_MODEL_CONTENT_CHARS, "returncode": process.returncode,
                       "stdout_bytes": len(process.stdout or b"")}
            self.operation_log.emit(
                level="ERROR", event_type="native_cli.response_error", component="harness.native-cli",
                message="Native CLI response was rejected: its content is over the limit",
                correlation={"request_id": request.request_id, "provider_id": self.route.provider_id},
                details=details, outcome="failed", durable=True)
            from .failure_mark import written
            written(error, event_type="native_cli.response_error", outcome="failed", details=details)
        except Exception:
            pass

    def _record_response_failure(
        self, error: ModelProviderError, process: _CapturedProcess, request: ModelRequest,
        *, event_type: str, message: str, prompt_tokens: int | None = None, request_need=None,
    ) -> None:
        """Retain bounded metadata for process exits and failed successful-exit responses."""
        if request_need is not None:
            error.request_context_need = request_need
        diagnostic = process.stderr or process.stdout
        error.process_returncode = process.returncode
        error.args = (f"{error}; diagnostic receipt "
                      f"sha256={hashlib.sha256(diagnostic).hexdigest()} bytes={len(diagnostic)}",)
        if error.response_observation is not None:
            observation = error.response_observation
            error.args = (f"{error}; rejected response sha256={observation.response_sha256} "
                          f"bytes={observation.response_bytes} chars={observation.content_chars}",)
        try:
            details = exit_diagnostics(
                process.stdout, process.stderr, process.returncode,
                stdout_lines=process.stdout_lines,
                started_monotonic_ns=process.started_monotonic_ns,
                completed_monotonic_ns=process.completed_monotonic_ns,
            )
            if any(row.get("code") in {"model_access_denied", "model_permission_denied"}
                   for row in details["summaries"]):
                error.model_access_refused = True
            # Source234: a live Codex turn.failed is raised as provider_failed; its structured code is the exact fact.
            if self.provider_name in ('grok', 'codex') and error.code in ('cli_exit_error', 'provider_failed'):
                # A fixed phrase or a structured error code. A Codex limit or sign-in refusal is typed as Grok's is.
                reported = {row.get('message_code', row.get('code')) for row in details['summaries']
                            if 'message_code' in row or 'code' in row}
                if reported & {'invalid_api_key', 'authentication_error'}:
                    error.signed_out = True
                codes = {'context_length_exceeded':'context_budget_exhausted',
                    'insufficient_quota':'provider_account_unavailable', 'invalid_api_key':'provider_account_unavailable',
                    'rate_limit_exceeded':'provider_rate_limited', 'internal_server_error':'provider_unavailable',
                    'transport_error':'provider_unavailable'}
                if len(reported) == 1 and next(iter(reported)) in codes:
                    error.code = codes[next(iter(reported))]
                    if error.code == 'provider_rate_limited':
                        from .model_route_cooling import cool
                        cool({'grok': 'xai.grok-cli', 'codex': 'openai.codex-cli', 'antigravity': 'google.antigravity-cli'}[self.provider_name])
                        from .cli_usage_read import after_refusal
                        after_refusal(self)  # Source334a: the login's own usage and reset, read once, off this path.
            if error.code == 'context_budget_exhausted' and prompt_tokens is not None:
                self._learn_overflow(error, request, prompt_tokens)
            if self.provider_name == "codex" and any(
                row.get("reason") == "workspace_routing_unauthorized" and row.get("http_status") == 401
                for row in details["summaries"]
            ):
                error.signed_out = True
                error.args = (f"{error}; Codex reports workspace routing returned 401; "
                              "check portable account/workspace access",)
            if self.operation_log is None:
                return
            details.update(_failure_block(error, process, message, details))  # Slice 5 (a)
            save_error_text(getattr(self.operation_log, "log_root", None), provider_id=self.route.provider_id,
                            request_id=request.request_id, returncode=process.returncode,
                            stdout=process.stdout, stderr=process.stderr)
            if error.response_observation is not None:
                details["response_observation"] = error.response_observation.as_dict()
            if getattr(error, "response_shape", None) is not None:
                details["response_shape"] = error.response_shape
            if self.provider_name == "grok":
                details["usage_lines"] = _grok_usage_lines(process.stdout)
            correlation = {"request_id": request.request_id, "provider_id": self.route.provider_id}
            if "AR_MCP_CALLER_ID" in self.environment:
                correlation["caller_id"] = self.environment["AR_MCP_CALLER_ID"]
            receipt = self.operation_log.emit(
                level="ERROR", event_type=event_type, component="harness.native-cli", message=message,
                correlation=correlation,
                details=details,
                durable=True,
            )
            # STEP1-G (G-2 c): the innermost row of a CLI route's failed call counts; the error carries its mark.
            from .failure_mark import written
            written(error, event_type=event_type, outcome=None, details=details)
            if (isinstance(receipt, dict) and isinstance(receipt.get("event_id"), str)
                    and re.fullmatch(r"log-[0-9a-f]{32}", receipt["event_id"])
                    and receipt.get("event_type") == event_type and isinstance(receipt.get("correlation"), dict)
                    # Source338a (L1): the row may carry its task's IDs too (a task_ids block); its own must match.
                    and all(receipt["correlation"].get(key) == value for key, value in correlation.items())
                    and isinstance(receipt.get("details"), dict)
                    and receipt["details"].get("returncode") == process.returncode):
                error.args = (f"{error}; diagnostic log {receipt['event_id']}; "
                              f"lookup logs.read correlation request_id={request.request_id} "
                              "include_archives=false; include archives only if current logs have no match",)
        except Exception as broken:
            # Diagnostics are secondary; never replace the original provider error. Slice 5 (a): counted, not silent.
            count = getattr(self.operation_log, "count_failure", None)
            if callable(count):
                try:
                    count(event_type, broken)
                except Exception:
                    pass

    def execute(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult:
        return self._admitted_execute(
            request,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            process_observer=None,
        )

    def execute_with_process_observer(
        self,
        request: ModelRequest,
        *,
        process_observer: NativeProcessObserver,
        cpu_millicores: int | None = None,
        operation_id: str | None = None,
        cancellation: CancellationSignal | None = None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None = None,
    ) -> ModelExecutionResult:
        """Execute with explicit exact-child lifecycle reporting."""

        if not isinstance(process_observer, NativeProcessObserver):
            raise TypeError("process_observer must implement NativeProcessObserver")
        if not self.process_group_recovery_supported:
            raise ModelProviderError(
                "unsupported_process_recovery",
                "Managed CLI execution requires a native Linux CLI route. "
                "Windows interop processes cannot be safely reclaimed by this harness.",
            )
        if (cpu_millicores is None) != (operation_id is None):
            raise ValueError("CPU claim and operation identity must be supplied together")
        return self._admitted_execute(
            request,
            cancellation=cancellation,
            on_stream_event=on_stream_event,
            process_observer=process_observer,
            cpu_millicores=cpu_millicores, operation_id=operation_id,
        )

    def _admitted_execute(self, request, **options):
        pool = getattr(self, "account_pool", None)
        if pool is None:
            return self._execute(request, **options)
        cli = pool.primary_executor(self, owner=self.environment.get("AR_MCP_CALLER_ID"), running=True)
        return cli._invoke(cli.adapter._execute, request, call_purpose="model request", **options)

    def _execute(
        self, request, *, cancellation, on_stream_event, process_observer,
        cpu_millicores=None, operation_id=None,
    ):
        if prepare := getattr(self, "prepare_profile", None):
            prepare()
        from .native_cli_retention import cli_login_use, grok_profile_use, maintain_grok_profiles
        home = self.environment.get('GROK_HOME') if self.provider_name == 'grok' else None
        target = self
        if getattr(request, "internal_effort", None) == "low" and (
            hasattr(self, "reasoning_effort") or hasattr(self, "_reasoning_effort")
        ):
            # Internal structured calls (e.g. conversation-quote memory) use low effort
            # on a per-call shallow copy so the route's configured effort stays unchanged.
            target = copy.copy(self)
            if hasattr(target, "reasoning_effort"):
                target.reasoning_effort = "low"
            if hasattr(target, "_reasoning_effort"):
                target._reasoning_effort = "low"
            target.effort_sent = "low"
        try:
            try:
                # Source292: shared with other app calls; waits while a Grok job holds this login (cli_job_runner).
                with grok_profile_use(home), cli_login_use(home, exclusive=False, cancelled=cancellation):
                    return target._execute_versioned(request, cancellation=cancellation,
                        on_stream_event=on_stream_event, process_observer=process_observer,
                        cpu_millicores=cpu_millicores, operation_id=operation_id)
            except BlockingIOError as error:
                raise ModelProviderError('provider_unavailable',
                    'CLI profile maintenance is finishing; retry the request.') from error
        finally:
            if home and self.managed_cli_state_root is not None:
                expected = Path(self.managed_cli_state_root).absolute() / 'harness/native-cli'
                if Path(home).absolute() in {expected / role / 'home/.grok' for role in ('worker', 'reviewer')}:
                    try:
                        report = maintain_grok_profiles(self.managed_cli_state_root)
                        if self.operation_log is not None and report['reclaimed_bytes']:
                            self.operation_log.emit(level='INFO', event_type='native_cli.retention',
                                component='harness.native-cli', message='Removed redundant idle CLI diagnostics',
                                details=report)
                    except Exception as error:
                        # Retention is optional, but failures remain diagnosable.
                        if self.operation_log is not None:
                            try:
                                self.operation_log.emit(level='WARNING', event_type='native_cli.retention_failed',
                                    component='harness.native-cli', message='CLI diagnostic cleanup was deferred',
                                    details={'exception_type': type(error).__name__})
                            except Exception:
                                pass

    def _execute_versioned(
        self,
        request: ModelRequest,
        *,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        process_observer: NativeProcessObserver | None,
        cpu_millicores: int | None = None,
        operation_id: str | None = None,
    ) -> ModelExecutionResult:
        if self.managed_cli_state_root is None:
            return self._execute_pinned(request, cancellation=cancellation,
                                        on_stream_event=on_stream_event, process_observer=process_observer,
                                        cpu_millicores=cpu_millicores, operation_id=operation_id)
        from .native_cli_runtime import NativeCliRuntimeStore
        from contextlib import ExitStack
        store = NativeCliRuntimeStore(self.managed_cli_state_root)
        with ExitStack() as stack:
            try:
                executable = stack.enter_context(store.execution("cli." + self.provider_name, self.executable))
            except BlockingIOError as error:
                raise ModelProviderError("provider_unavailable", "CLI release activation is in progress; retry the request.") from error
            # A dispatch-local snapshot holds a shared lease through process
            # completion. Concurrent calls never mutate the route or binary.
            bound = copy.copy(self)
            bound.executable = _resolve_executable(executable)
            return bound._execute_pinned(request, cancellation=cancellation,
                                          on_stream_event=on_stream_event, process_observer=process_observer,
                                        cpu_millicores=cpu_millicores, operation_id=operation_id)

    def _execute_pinned(self, request: ModelRequest, **options) -> ModelExecutionResult:
        """The one place that sees how a call ended. A failed exit is raised after the process has closed."""
        from .model_route_cooling import note_call
        watched = {}
        failure = None
        started_at_ns = time.time_ns()
        started_at = time.time()
        try:
            return self._run_pinned(request, watched=watched, **options)
        except BaseException as error:
            failure = error
            raise
        finally:
            state_root = self.managed_cli_state_root or getattr(self, "managed_sdk_state_root", None)
            if (state_root is not None and watched.get("watch") is not None and
                    (failure is None or isinstance(failure, ModelProviderError)
                     and not isinstance(failure, ModelExecutionCancelled))):
                from .native_cli_auth import record_cli_reply
                record_cli_reply(state_root, ANSWERING_MODEL_TRANSPORTS.get(self.provider_name),
                                 self.environment, started_at_ns, failed=failure is not None,
                                 signed_out=getattr(failure, "signed_out", False) or getattr(failure, "status_code", None) == 401)
            if failure is not None and watched.get("watch") is not None:
                try:  # Source253: whether anything arrived, so a network wait knows a retry repeats nothing.
                    failure.first_event_seen = watched["watch"].first_event_at is not None
                except AttributeError:
                    pass
            record_call(watched.get("watch"), provider_id=self.route.provider_id, model=self.route.model,
                        request_id=getattr(request, "request_id", None), error=failure)
            from .model_call_record import note as record_shadow, route_identity  # Source281: never waits.
            record_shadow(watch=watched.get("watch"), route=self.route.provider_id, transport=self.provider_name,
                          model=self.route.model, effort=self.effort_sent, request=request, started_at=started_at,
                          error=failure, route_key=route_identity(self),
                          kind={"grok": "grok_text", "codex": "codex_agent_message",
                                "claude-sdk": "claude_block"}.get(self.provider_name, "unwatched"))
            # Source332a review F2: the route's model, so a call that works also clears its model's mark (a
            # Claude limit on one model family). No origin: a CLI's rate limits are its login's.
            note_call(self.route.provider_id, failure, started_at=started_at, model=self.route.model)

    def _learn_overflow(self, error, request, prompt_tokens):
        """Source234: use the refused prompt's admission estimate as the bound for later requests."""
        from .model_context_budget import context_ceiling
        from .model_request_context import learn_window
        if learn_window(self.route, request, prompt_tokens, self.limits_scope):
            error.args = (f"{error}; this route now fits requests below {context_ceiling(self)} tokens",)

    def _record_prompt_shape(self, request, prompt, instruction_prefix):
        """Source233: where consecutive prompts first differ, without their text (prompt-cache diagnosis)."""
        try:  # Source234: the log lookup too; an optional record never fails the call (test_cli_context_gate).
            if self.operation_log is None:
                return
            def short(data):
                return hashlib.sha256(data).hexdigest()[:12]
            sent = (instruction_prefix or b'') + prompt
            self.operation_log.emit(
                level="INFO", event_type="native_cli.prompt_shape", component="harness.native-cli",
                message="Native CLI prompt shape: sizes and hashes only",
                correlation={"request_id": request.request_id, "provider_id": self.route.provider_id},
                details={"bytes": len(sent), "instruction_bytes": len(instruction_prefix or b''), "chunk_bytes": 2048,
                         # Source239: the tool catalog as sent, and the blocks the prompt goes in.
                         "tool_bytes": len(json.dumps([tool.as_dict() for tool in request.tools], ensure_ascii=False,
                                                      sort_keys=True, separators=(",", ":")).encode("utf-8")),
                         "blocks": prompt.count(PROMPT_BLOCK_SEPARATOR.encode()) + 1 if self.prompt_blocks else 1,
                         "part_shapes": [f"{message.role}:{len(message.content.encode('utf-8'))}:"
                                      f"{short(message.content.encode('utf-8'))}" for message in request.messages[:64]],
                         "chunk_hashes": [short(sent[start:start + 2048])
                                    for start in range(0, min(len(sent), 256 * 1024), 2048)]})
        except Exception:
            pass  # Optional diagnostics must never turn a valid call into a failure.

    def _run_pinned(
        self,
        request: ModelRequest,
        *,
        watched: dict,
        cancellation: CancellationSignal | None,
        on_stream_event: Callable[[ModelStreamEvent], None] | None,
        process_observer: NativeProcessObserver | None,
        cpu_millicores: int | None = None,
        operation_id: str | None = None,
    ) -> ModelExecutionResult:
        if not isinstance(request, ModelRequest):
            raise TypeError("request must be a ModelRequest")
        if any(message.image_artifact_ids for message in request.messages):
            raise ModelProviderError("vision_unavailable", "CLI text routes cannot consume image artifact requests")
        prompt, instruction_prefix = self._prepared_prompt(request)
        self._record_prompt_shape(request, prompt, instruction_prefix)
        sent_bytes = len(prompt) + len(instruction_prefix or b'')
        if sent_bytes > MAX_MODEL_REQUEST_BYTES:
            raise ModelProviderError('request_too_large', 'Combined CLI context exceeds its byte limit')
        from .model_context_budget import context_limits
        from .model_request_context import HTTP_CONTEXT_OVERHEAD_TOKENS, estimate_http_context_tokens
        limits = context_limits(self)
        limit = limits.ceiling  # Source273: whether a request fits is the ceiling's question.
        estimate = estimate_http_context_tokens(prompt + (instruction_prefix or b''), request.max_output_tokens,
                                                bytes_per_token=limits.bytes_per_token)
        prompt_tokens = estimate - request.max_output_tokens - HTTP_CONTEXT_OVERHEAD_TOKENS
        request_need = (sent_bytes, request.max_output_tokens + HTTP_CONTEXT_OVERHEAD_TOKENS)
        # CLI usage can include hidden instructions and internal turns outside these prompt bytes.
        if limit is not None and estimate - PROMPT_TEXT_TOKENS > limit:
            error = ModelProviderError('context_budget_exhausted',
                f'This CLI request exceeds its configured context, including tools and answer reserve ({estimate} of {limit} tokens). '
                'Use a smaller task/context or select a connection with a larger confirmed allowance.')
            error.request_context_need = request_need
            raise error
        prompt_path = self._prompt_file(prompt)
        schema_path = None
        instruction_path = None
        # Pairs this call's request_fingerprint with its response_observation even when one
        # request_id is executed more than once.
        native_call_id = os.urandom(6).hex()
        call_started_ns = time.monotonic_ns()
        event_count = 0
        waiting_start: tuple[int, int, float] | None = None

        def start_retry(status: str, attempt: int, max_attempts: int, delay: float) -> None:
            nonlocal event_count, waiting_start
            if not request.stream or on_stream_event is None:
                return
            activity_status, label = {
                "scheduled": ("waiting", "Waiting to start model"),
                "started": ("completed", "Model started"),
                "failed": ("failed", "Model start failed"),
                "cancelled": ("cancelled", "Model start cancelled"),
            }[status]
            event = activity_event(
                "native-model-start", "model", activity_status, label,
                details={"attempt": attempt, "max_attempts": max_attempts, "delay_seconds": delay},
            )
            waiting_start = (attempt, max_attempts, delay) if status == "scheduled" else None
            event_count += 1
            on_stream_event(ModelStreamEvent(
                sequence=event_count, event_type=event.event_type, activity=event.activity,
            ))

        def show_state(state: str) -> None:
            nonlocal event_count
            if not request.stream or on_stream_event is None:
                return
            event = activity_event("chat-model", "model", "running", state.capitalize())
            event_count += 1
            on_stream_event(ModelStreamEvent(sequence=event_count, event_type=event.event_type, activity=event.activity))

        # A worker has a next step after a thinking stop. A chat gets one with the backup turn.
        # Source145: the watch stops Codex and Claude too. Their rows (about 24 h to 2026-11-03): Codex 328 good calls,
        # first event at most 58.4 s and longest gap 12.2 s, and its only failures sat silent to the saved limit;
        # Claude 15 good calls, 21.6 s and 9.3 s. The 120 s limits sit above all of them.
        # Source147: Codex writes its answer only when the turn ends, so "wrote nothing yet" is the whole turn there.
        # Its silence is stopped by the quiet limit and its length by the saved limit.
        record_kind = {"grok": "grok_text", "codex": "codex_agent_message",
                       "claude-sdk": "claude_block"}.get(self.provider_name)
        limits, basis = CLI_LIMITS, None
        if record_kind is not None:  # The same key the call's record row is written under (_execute_pinned).
            from .model_call_record import route_identity
            limits, basis = learned_limits(CLI_LIMITS, deadline=self.timeout_seconds, route=self.route.provider_id,
                                           model=self.route.model, kind=record_kind, effort=self.effort_sent,
                                           request=request, route_key=route_identity(self))
        limits = (replace(limits, stop_thinking=True) if not request.stream and self.provider_name != "codex"
                  else limits)
        watch = watched["watch"] = (
            CallWatch(limits, on_state=show_state if self.provider_name == "grok" else None)
            if self.provider_name in ("grok", "codex", "claude-sdk") else None)
        if watch is not None:
            watch.limit_basis = basis
            watch.progress_quiet = CLI_LIMITS.quiet  # A raised watch limit never lengthens a budget or end.
        attach_watch(cancellation, watch)  # Source307b

        grok_streaming = False  # Source291: once Grok streams typed lines, an untyped line is not its end.

        def native_activity(raw_line: bytes) -> None:
            nonlocal event_count, grok_streaming
            if not raw_line.strip():
                return
            if watch is not None:
                watch.alive()  # Any output proves the process is up, even before the model says anything.
            # Inspect terminal protocol status and project only explicit tool
            # lifecycle events. Reasoning/answer payloads are not activity text.
            try:
                document = loads_bounded_json(raw_line, max_bytes=MAX_NATIVE_CLI_LINE_BYTES)
            except (ValueError, UnicodeDecodeError):
                return  # The final parser remains the authority for validity.
            if not isinstance(document, Mapping):
                return
            # Run independently of UI streaming. Generic Codex error events can
            # precede successful transport recovery; only terminal events stop it.
            if self.provider_name == "grok" and watch is not None:
                if document.get("type") == "thought":
                    watch.thinking()
                elif document.get("type") == "text":
                    watch.writing()
            elif self.provider_name == "codex" and watch is not None:
                item = document.get("item")
                kind = item.get("type") if isinstance(item, Mapping) else None
                if kind == "agent_message":
                    watch.writing()
                elif kind is not None:
                    watch.thinking()  # Source147: reasoning, a command or a file change all show the turn working.
            elif self.provider_name == "claude-sdk" and watch is not None and document.get("type") == "progress":
                (watch.thinking if document.get("stage") == "thinking" else watch.writing)()
            terminal = (
                self.provider_name == "codex"
                and document.get("type") in ("turn.failed", "turn.completed")
            ) or (self.provider_name == "grok" and (document.get("type") == "end" or (
                # An untyped line ends only the one-document form an older CLI sends, never a stream.
                document.get("type") is None and not grok_streaming)))
            if self.provider_name == "grok" and document.get("type") in _GROK_TYPED_LINES:
                grok_streaming = True
            if terminal:
                status = _finish_from_mapping(document)
                if (self.provider_name == "codex" and document.get("type") == "turn.failed") or status in ("failed", "error", "cancelled", "canceled"):
                    code = "provider_cancelled" if status in ("cancelled", "canceled") else "provider_failed"
                    raise _NativeCliTerminalFailure(code, f"{self.provider_name.title()} CLI reported a terminal {status if code == 'provider_cancelled' else 'failure'}")
            if not request.stream or on_stream_event is None:
                return
            stage = document.get("type")
            item = document.get("item")
            if stage not in ("item.started", "item.completed") or not isinstance(item, Mapping):
                return
            kind = item.get("type")
            if kind not in ("command_execution", "mcp_tool_call", "web_search", "file_change"):
                return
            event_count += 1
            failed = item.get("status") == "failed" or item.get("exit_code") not in (None, 0)
            event = activity_event(
                "native-" + str(item.get("id", event_count)), "tool",
                "running" if stage == "item.started" else "failed" if failed else "completed",
                {"command_execution": "Run command", "mcp_tool_call": "Call connected tool",
                 "web_search": "Search the web", "file_change": "Update files"}[kind],
                details={key: item[key] for key in ("command", "server", "tool", "query", "exit_code") if key in item},
            )
            on_stream_event(ModelStreamEvent(
                sequence=event_count, event_type=event.event_type, activity=event.activity,
            ))

        try:
            command = self._command(request, prompt_path)
            if instruction_prefix is not None:
                # Dispatch-private content is passed by file, never in argv or a
                # shared config. Rebuilt from current AR context on every call.
                descriptor, filename = tempfile.mkstemp(
                    prefix='agent-rocko-codex-context-', suffix='.txt', dir=self.scratch_root)
                instruction_path = Path(filename)
                with os.fdopen(descriptor, 'wb') as output:
                    output.write(instruction_prefix)
                command[-1:-1] = ['--config', 'model_instructions_file=' + json.dumps(
                    _native_cli_path_argument(self.executable, instruction_path))]
            schema = self._output_schema(request)
            if schema is not None:
                # A unique file per dispatch avoids shared-adapter races. Codex
                # consumes its schema by path; keep stdin as the prompt channel.
                descriptor, filename = tempfile.mkstemp(
                    prefix="agent-rocko-codex-schema-", suffix=".json", dir=self.scratch_root)
                schema_path = Path(filename)
                with os.fdopen(descriptor, "wb") as output:
                    output.write(schema.encode("utf-8"))
                command[-1:-1] = ["--output-schema",
                    _native_cli_path_argument(self.executable, schema_path)]
            if self.operation_log is not None:
                # Emitted before launch, so a call that times out or fails still has its shape.
                # Taken from the command as built here, before any CPU wrapper adds flags;
                # Codex passes its schema by file, Grok inside argv.
                sent_schema = schema if schema is not None else _json_schema_argument(command)
                try:
                    self.operation_log.emit(
                        level='INFO', event_type='native_cli.request_fingerprint',
                        component='model.native_cli', message='Prepared native model cache inputs.',
                        correlation={'request_id': request.request_id},
                        details={'provider': self.provider_name, 'model': self.route.model,
                            'native_call_id': native_call_id,
                            'leading_instruction_sha256': hashlib.sha256(instruction_prefix or b'').hexdigest(),
                            'leading_instruction_bytes': len(instruction_prefix or b''),
                            'response_schema_present': sent_schema is not None,
                            'response_schema_sha256': hashlib.sha256((sent_schema or '').encode('utf-8')).hexdigest(),
                            'response_schema_bytes': len((sent_schema or '').encode('utf-8')),
                            'body_bytes': len(prompt),
                            'tools_present': bool(request.tools),
                            'tool_count': len(request.tools or ()),
                            'flags': _flag_names(command),
                            'prefix_sha256': _prefix_digests(prompt)},
                        outcome='prepared', durable=False,
                    )
                except Exception:
                    pass  # Diagnostic delivery cannot prevent model execution.
            environment = self.environment
            if cpu_millicores is not None:
                # Dispatch-local limits follow the admitted receipt through both
                # managed runtime wrappers. Never mutate a shared adapter.
                command, environment = bounded_native_cpu_launch(
                    command, environment, cpu_millicores=cpu_millicores,
                    operation_id=operation_id,
                )
            process = _run_bounded_process(
                command,
                stdin_bytes=prompt if prompt_path is None else b"",
                cwd=self._execution_workspace(request),
                environment=environment,
                timeout_seconds=self.timeout_seconds,
                cancellation=cancellation,
                process_observer=process_observer,
                on_stdout_line=native_activity,
                on_start_retry=start_retry if request.stream and on_stream_event is not None else None,
                contain_process_tree=self.process_group_recovery_supported,
                watch=watch,
            )
        except BaseException as error:
            if isinstance(error, ModelExecutionCancelled):
                self._record_cancelled(request, native_call_id, call_started_ns)
            if isinstance(error, _NativeCliTerminalFailure) and error.captured_process is not None:
                self._record_response_failure(error, error.captured_process, request,
                    event_type="native_cli.response_error", message="Native CLI reported a terminal failure during execution",
                    prompt_tokens=prompt_tokens, request_need=request_need)
            elif (isinstance(error, ModelProviderError) and error.code == "timeout"
                    and isinstance(getattr(error, "captured_process", None), _CapturedProcess)):
                self._record_response_failure(error, error.captured_process, request,
                    event_type="native_cli.timeout", message="Native CLI timed out; owned process cleanup confirmed")
            if waiting_start is not None:
                attempt, maximum, _delay = waiting_start
                try:
                    start_retry(
                        "cancelled" if isinstance(error, ModelExecutionCancelled) else "failed",
                        attempt, maximum, 0.0,
                    )
                except BaseException:
                    # Feedback is secondary to the original launch failure.
                    pass
            raise
        finally:
            for temporary_path in (prompt_path, schema_path, instruction_path):
                if temporary_path is None:
                    continue
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as cleanup_error:
                    # A leftover temp file never replaces the call's own result or error (auditor's batched list).
                    if self.operation_log is not None:
                        try:
                            self.operation_log.emit(
                                level="WARNING", event_type="native_cli.temp_cleanup_failed",
                                component="model.native_cli", message="A native CLI temp file was left behind",
                                correlation={"request_id": request.request_id,  # Source338a (B4)
                                             "provider_id": self.route.provider_id},
                                details={"errno": errno.errorcode.get(cleanup_error.errno or 0)},
                                outcome="failed", durable=False)
                        except Exception:
                            pass
        if _cancelled(cancellation):
            self._record_cancelled(request, native_call_id, call_started_ns)
            raise ModelExecutionCancelled()
        if process.returncode != 0:
            error = ModelProviderError(
                "cli_exit_error",
                "native CLI exited unsuccessfully",
                process_returncode=process.returncode,
            )
            self._record_response_failure(error, process, request,
                event_type="native_cli.exit_error", message="Native CLI exited unsuccessfully", prompt_tokens=prompt_tokens, request_need=request_need)
            raise error
        parsed = None
        try:
            parsed = self._parse(process)
            content, finish_reason, tool_calls = _normalized_native_tool_response(
                parsed, request, fixed_fields=self._fixed_tool_response_fields,
                encoded_tool_arguments=self._encoded_tool_arguments
            )
            if not request.tools and getattr(self, '_review_contract', None) == 'orchestration.v2':
                from .orchestration_review import validate_workflow_review_shape
                try:
                    validate_workflow_review_shape(content)
                except (TypeError, ValueError) as error:
                    raise ModelProviderError('review_contract_invalid',
                        'No-tool workflow review did not match its required response schema') from error
        except ModelProviderError as error:
            # A zero exit status does not imply a successful provider turn.
            # Preserve the parser's code; reported labels never authorize retries.
            # Only a fully parsed, terminal response can supply correction evidence.
            # Retain facts about the rejected answer, never its private text.
            if parsed is not None and parsed.finish_reason in {"stop", "end_turn", "completed", "length"}:
                try:
                    raw = parsed.content.encode("utf-8")
                    error.response_observation = ModelResponseObservation(
                        request.request_id, parsed.finish_reason, parsed.usage,
                        hashlib.sha256(raw).hexdigest(), len(raw), len(parsed.content),
                    )
                except (UnicodeError, TypeError, ValueError):
                    pass  # Diagnostic failure cannot hide the original rejection.
            if error.code == "invalid_json_output" and parsed is not None:
                rejected = parsed.content
                field = parsed.source_field
                if request.tools:
                    try:
                        wire = loads_bounded_json(rejected.encode("utf-8"), max_bytes=MAX_MODEL_REQUEST_BYTES)
                        if isinstance(wire, Mapping) and isinstance(wire.get("content"), str):
                            rejected = wire["content"]
                            field = (field + "." if field else "") + "assistant_content"
                    except (BoundedJsonError, ValueError, UnicodeError):
                        pass
                try:
                    error.response_shape = rejected_json_observation(rejected,
                        json_failure="not_strict" if error.__cause__ is not None else "not_object",
                        source_field=field, document_keys=parsed.document_keys)
                except Exception:
                    pass  # Optional format diagnostics never replace the original rejection.
            self._record_response_failure(error, process, request,
                event_type="native_cli.response_error", message="Native CLI response was rejected", prompt_tokens=prompt_tokens, request_need=request_need)
            raise
        if len(content) > MAX_MODEL_CONTENT_CHARS:
            too_large = ModelProviderError("response_too_large", "native CLI assistant content exceeds limit")
            self._record_too_large(request, process, len(content), too_large)  # Source338a (B4): a row; the same error.
            raise too_large
        if _cancelled(cancellation):
            self._record_cancelled(request, native_call_id, call_started_ns)
            raise ModelExecutionCancelled()
        if request.stream and on_stream_event is not None:
            event_count += 1
            on_stream_event(
                ModelStreamEvent(
                    sequence=event_count,
                    event_type="tool.delta" if tool_calls else "content.delta",
                    delta=content,
                    observed_model=parsed.observed_model,
                    finish_reason=finish_reason,
                )
            )
        if self.operation_log is not None and parsed.cache_usage is not None:
            try:
                self.operation_log.emit(
                    level="INFO", event_type="native_cli.cache_usage", component="harness.native-cli",
                    message="Native CLI terminal input-cache counters",
                    correlation={"request_id": request.request_id, "provider_id": self.route.provider_id},
                    details={"basis": ("normalized_grok_terminal_usage" if self.provider_name == "grok"
                                       else "provider_reported_terminal_usage"), **parsed.cache_usage},
                )
            except Exception:
                # Optional diagnostics must never turn a valid result into failure.
                pass
        latency_ms = (
            process.completed_monotonic_ns - process.started_monotonic_ns
        ) / 1_000_000
        # Keep the legacy result field for saved-run compatibility. These CLIs
        # report a buffered result/message, not a provider's first generated token.
        time_to_first_token_ms = (
            parsed.content_observed_monotonic_ns - process.started_monotonic_ns
        ) / 1_000_000
        if self.operation_log is not None:
            try:
                self.operation_log.emit(
                    level="INFO", event_type="native_cli.response_observation",
                    component="harness.native-cli",
                    message="Native CLI output timing and selected terminal usage",
                    correlation={"request_id": request.request_id, "provider_id": self.route.provider_id},
                    details={
                        "observed_model": parsed.observed_model,
                        "output_timing_basis": parsed.output_timing_basis,
                        "output_observed_ms": time_to_first_token_ms,
                        "process_latency_ms": latency_ms,
                        "usage": _terminal_usage_observation(parsed.terminal_usage),
                        # The request's shape is on native_cli.request_fingerprint (same native_call_id).
                        # stream_event_count is AR's projected activity only: Grok's buffered
                        # document exposes no internal step count.
                        "native_call_id": native_call_id,
                        "child_cpu_ms": process.child_cpu_ms,
                        "document_keys": list(parsed.document_keys or ()),
                        "stream_event_count": event_count,
                        # More than one usage line means the CLI ran more than one turn inside this call.
                        **({"usage_lines": _grok_usage_lines(process.stdout)} if self.provider_name == "grok" else {}),
                        **({"provider_observation": dict(parsed.provider_observation)}
                           if parsed.provider_observation is not None else {}),
                    },
                )
            except Exception:
                # Optional measurement must preserve the primary result.
                pass
        self.note_answering_model(parsed.observed_model)  # Source315a
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=parsed.observed_model,
            privacy=self.route.privacy,
            content=content,
            finish_reason=finish_reason,
            usage=parsed.usage,
            started_at_ns=process.started_at_ns,
            completed_at_ns=process.completed_at_ns,
            latency_ms=latency_ms,
            time_to_first_token_ms=time_to_first_token_ms,
            stream_event_count=event_count,
            response_sha256=hashlib.sha256(parsed.content.encode("utf-8")).hexdigest(),
            cached_prompt_tokens=(None if parsed.cache_usage is None or parsed.usage is None
                or parsed.cache_usage['input_tokens'] != parsed.usage.prompt_tokens
                else parsed.cache_usage['cached_input_tokens']),
            request_bytes=len(prompt) + len(instruction_prefix or b''),
            response_bytes=len(process.stdout),
            tool_calls=tool_calls,
        )


# Source187: the Codex cache seeds (Sources 182-184) are removed. P182L measured `exec resume --ephemeral` keeping
# each call in the seed (about 7x the tokens), so every Codex call is one plain `exec --ephemeral` call.


# Source314a (TRIAL16): with no level sent, Grok as lead reasoned at its CLI's own default: 73,381 of 78,958 output
# tokens over 15 calls, 1,395 s, where Codex at medium took 150 s on the same prompts. A CLI route with no reasoning
# level set sends this one, for lead calls and own-tools jobs alike (both read the adapter). A level set on the route
# always wins. Claude's route already did this.
DEFAULT_CLI_REASONING = "medium"


def sent_reasoning(configured):
    """The reasoning level a CLI adapter puts on its command line: the route's own, else the one default."""
    return configured or DEFAULT_CLI_REASONING


class CodexCliModelAdapter(NativeCliModelAdapter):
    """Fresh, read-only, ephemeral ``codex exec --json`` adapter."""

    provider_name = "codex"
    _encoded_tool_arguments = True
    login_environment_name = "CODEX_HOME"  # Source273

    @property
    def host_only_exchange(self):
        """A bound turn runs in the read-only sandbox with web search, subagents, the shell tool, apps, plugins, goals
        and the MCP bridge off (_command), so sending it again changes nothing, as with Grok."""
        return getattr(self, "_host_mediated", False) is True

    def _prepared_prompt(self, request: ModelRequest) -> tuple[bytes, bytes | None]:
        if not self._uses_host_tools(request):
            return super()._prepared_prompt(request)
        leading = []
        for message in request.messages:
            if message.role != 'system':
                break
            leading.append(message)
        if not leading or len(leading) == len(request.messages):
            return super()._prepared_prompt(request)
        # Keep later system/status messages in their original position. Only
        # leading host instructions form the stable native prefix. Files have
        # unique paths but identical content can reuse a provider prefix cache.
        prefix = ('Follow these ordered AR system messages for this one bounded call.\n' +
            json.dumps([message.as_dict() for message in leading], ensure_ascii=False,
                       allow_nan=False, separators=(',', ':'))).encode('utf-8')
        from dataclasses import replace
        body = self._encode_prompt(replace(request, messages=request.messages[len(leading):]))
        return body, prefix

    def _output_schema(self, request: ModelRequest) -> str | None:
        return _grok_tool_response_schema(request, fixed_fields=True, encoded_arguments=True) or self._review_schema(request)

    def __init__(
        self,
        *,
        model: str = CONFIGURED_DEFAULT_MODEL,
        reasoning_effort: str | None = None,
        service_tier: str | None = None,
        executable: str | Path = "codex",
        workspace_root: str | Path,
        scratch_root: str | Path,
        timeout_seconds: float = 300,
        environment: Mapping[str, str] | None = None,
        mcp_executable: str | Path | None = None,
        operation_log: OperationDebugLog | None = None,
        managed_cli_state_root: str | Path | None = None,
    ) -> None:
        if reasoning_effort is not None and (
            not isinstance(reasoning_effort, str)
            or reasoning_effort not in {"default", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}
        ):
            raise ValueError("Invalid Codex reasoning_effort")
        self.reasoning_effort = None if reasoning_effort == "default" else sent_reasoning(reasoning_effort)
        self.effort_sent = self.reasoning_effort or "cli-default"
        if service_tier is not None and service_tier != "fast":
            raise ValueError("Codex service_tier must be fast or None")
        self.service_tier = service_tier
        super().__init__(
            ModelRoute(
                "openai.codex-cli",
                "https://chatgpt.com/codex-cli",
                model,
                "remote_allowed",
            ),
            executable=executable,
            workspace_root=workspace_root,
            scratch_root=scratch_root,
            timeout_seconds=timeout_seconds,
            environment=environment,
            mcp_executable=mcp_executable,
            operation_log=operation_log,
            managed_cli_state_root=managed_cli_state_root,
        )

    def _command(self, request: ModelRequest, prompt_path: Path | None) -> list[str]:
        del prompt_path
        command = [
            self.executable,
            "exec",
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            # AR owns tool routing, network policy and team resource accounting.
            "--config",
            'web_search="disabled"',
            "--config",
            "features.multi_agent=false",
            # Each AR call is a fresh, single-turn process. HTTP avoids repeated
            # WebSocket handshakes/reconnects before the CLI's HTTP fallback.
            "--config",
            'model_provider="ar_codex_http"',
            "--config",
            'model_providers.ar_codex_http={name="OpenAI",wire_api="responses",'
            'requires_openai_auth=true,supports_websockets=false}',
            "--sandbox",
            "read-only",
            "--color",
            "never",
            "--skip-git-repo-check",
            "--cd",
            str(self.workspace_root),
        ]
        if self.mcp_executable is not None:
            mcp_command = json.dumps(self.mcp_executable, ensure_ascii=True)
            command.extend(
                [
                    "--config",
                    f"mcp_servers.agent_rocko.command={mcp_command}",
                    "--config",
                    "mcp_servers.agent_rocko.args=[]",
                    "--config",
                    # Host-mediated requests already disclose the exact AR tools.
                    # Do not also expose the bridge as a second execution path.
                    f"mcp_servers.agent_rocko.enabled={'false' if self._uses_host_tools(request) else 'true'}",
                    "--config",
                    f"mcp_servers.agent_rocko.required={'false' if self._uses_host_tools(request) else 'true'}",
                    "--config",
                    # Measured cold initialization needs bounded headroom; the enclosing request deadline still applies.
                    "mcp_servers.agent_rocko.startup_timeout_sec=30",
                ]
            )
            caller_id = self.environment.get("AR_MCP_CALLER_ID")
            if caller_id is not None:
                command.extend([
                    "--config",
                    "mcp_servers.agent_rocko.env.AR_MCP_CALLER_ID="
                    + json.dumps(caller_id, ensure_ascii=True),
                ])
        if self.reasoning_effort is not None:
            command.extend([
                "--config",
                "model_reasoning_effort="
                + json.dumps(self.reasoning_effort, ensure_ascii=True),
            ])
        if self.route.model != CONFIGURED_DEFAULT_MODEL:
            command.extend(["--model", self.route.model])
        if self.service_tier is not None:
            command.extend(["--config", "service_tier=" + json.dumps(self.service_tier)])
        if self._uses_host_tools(request):
            # AR executes the disclosed tools and owns task continuation. Avoid
            # loading duplicate CLI-native facilities into these bounded calls.
            # Intentional native requests retain their existing CLI and MCP path.
            for feature in ("shell_tool", "apps", "plugins", "goals"):
                command.extend(["--config", f"features.{feature}=false"])
        command.append("-")
        return command

    def _parse(self, process: _CapturedProcess) -> _ParsedCliResult:
        return _codex_result(process, self.route.model)


# Claude can reuse prompt blocks. Grok always starts with a unique conversation id.
CLI_CACHE_SESSIONS_ENV = "AR_HARNESS_CLI_CACHE_SESSIONS"
GROK_SESSION_DELETE_SECONDS = 10.0
GROK_DELETE_RETRY_SECONDS = 60.0
_grok_sessions_lock = threading.Lock()
_grok_call = threading.local()
# Source187 (auditor 103009; measured p50 0.315 s, p95 0.717 s): one background thread has the CLI delete each call's
# conversation, so the call's result never waits for it and parallel calls never launch parallel deletes. Until the CLI
# confirms a delete, the id stays busy and stays in AR's record in its scratch folder, so a later start deletes it. A
# real Grok run: deleting an id that is already gone exits 0, so a retried id leaves the record.
GROK_DELETE_BACKLOG = 64  # More waiting than this: the call deletes its own conversation, as before.
GROK_DELETE_RECORD = "grok-conversations-to-delete.json"
_grok_delete_queue: queue.Queue = queue.Queue(maxsize=GROK_DELETE_BACKLOG)
# "left": scratch folder -> ids not yet confirmed deleted; "swept": folders whose record this process has read.
_grok_delete_state: dict[str, Any] = {"thread": None, "left": {}, "swept": set()}


def _grok_delete_worker() -> None:
    while True:
        adapter, session, request = _grok_delete_queue.get()
        try:
            adapter._finish_delete(session, request)
        except Exception:
            pass  # The one deleter never stops; the id stays recorded for a later start.
        finally:
            _grok_delete_queue.task_done()


def _start_grok_deleter() -> None:
    """Caller holds _grok_sessions_lock."""
    thread = _grok_delete_state["thread"]
    if thread is None or not thread.is_alive():
        thread = threading.Thread(target=_grok_delete_worker, name="grok-conversation-delete", daemon=True)
        _grok_delete_state["thread"] = thread
        thread.start()


class GrokCliModelAdapter(NativeCliModelAdapter):
    """Fresh, headless ``grok`` adapter with its native read-only tools."""

    provider_name = "grok"
    _fixed_tool_response_fields = True
    login_environment_name = "GROK_HOME"  # Source273

    @property
    def host_only_exchange(self):
        """A bound turn runs read-only in plan mode with no subagents, web or MCP, so sending it again changes nothing."""
        return getattr(self, "_host_mediated", False) is True

    def __init__(
        self,
        *,
        model: str = CONFIGURED_DEFAULT_MODEL,
        executable: str | Path = "grok",
        workspace_root: str | Path,
        scratch_root: str | Path,
        timeout_seconds: float = 300,
        environment: Mapping[str, str] | None = None,
        mcp_executable: str | Path | None = None,
        reasoning_effort: str | None = None,
        max_turns: int | None = None,
        operation_log: OperationDebugLog | None = None,
        mediated_workspace_root: str | Path | None = None,
        managed_cli_state_root: str | Path | None = None,
    ) -> None:
        if reasoning_effort is not None and (
            not isinstance(reasoning_effort, str)
            or reasoning_effort not in {"default", "low", "medium", "high", "xhigh"}
        ):
            raise ValueError("reasoning_effort must be low, medium, high, xhigh, or None")
        self._reasoning_effort = None if reasoning_effort == "default" else sent_reasoning(reasoning_effort)
        self.effort_sent = self._reasoning_effort or "cli-default"
        if max_turns is not None and (type(max_turns) is not int or not 1 <= max_turns <= 200):
            raise ValueError("Grok max_turns must be an integer between 1 and 200")
        self.max_turns = max_turns
        super().__init__(
            ModelRoute(
                "xai.grok-cli",
                "https://x.ai/cli",
                model,
                "remote_allowed",
            ),
            executable=executable,
            workspace_root=workspace_root,
            scratch_root=scratch_root,
            timeout_seconds=timeout_seconds,
            environment=environment,
            mcp_executable=mcp_executable,
            operation_log=operation_log,
            managed_cli_state_root=managed_cli_state_root,
        )
        self.mediated_workspace_root = (
            None if mediated_workspace_root is None
            else _workspace(mediated_workspace_root, "mediated_workspace_root", pending=managed_cli_state_root is not None)
        )
        if self.mediated_workspace_root == self.workspace_root:
            raise ValueError("Grok mediated and native workspaces must be distinct")

    def _execution_workspace(self, request: ModelRequest) -> Path:
        if not self._uses_host_tools(request) or self.mcp_executable is None:
            return self.workspace_root
        root = self.mediated_workspace_root
        if root is None:
            raise ModelProviderError(
                "cli_tool_boundary_unavailable", "Grok host-mediated workspace is not configured"
            )
        # Keep two fixed configurations. Siblings must never toggle a shared
        # project's MCP settings while another CLI call is using them.
        config = root / ".grok" / "config.toml"
        expected = _grok_mcp_config_bytes(self.mcp_executable, enabled=False)
        try:
            valid = (
                not root.is_symlink() and root.is_dir()
                and not config.parent.is_symlink()
                and not config.is_symlink() and config.is_file()
                and config.stat().st_nlink == 1 and config.stat().st_size == len(expected)
                and config.read_bytes() == expected
            )
        except OSError:
            valid = False
        if not valid:
            raise ModelProviderError(
                "cli_tool_boundary_unavailable", "Grok host-mediated MCP configuration changed"
            )
        return root

    def _prompt_file(self, prompt: bytes) -> Path:
        try:
            prompt_text = prompt.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ModelProviderError(
                "invalid_request", "Grok prompt payload was not UTF-8"
            ) from exc
        prompt = json.dumps(
            {
                "type": "acp",
                "content": [{"type": "text", "text": prompt_text}],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(prompt) > MAX_MODEL_REQUEST_BYTES:
            raise ModelProviderError(
                "request_too_large", "Grok ACP prompt payload exceeds limit"
            )
        descriptor, name = tempfile.mkstemp(
            prefix="agent-rocko-grok-",
            suffix=".json",
            dir=self.scratch_root,
        )
        try:
            with os.fdopen(descriptor, "wb", closefd=True) as stream:
                stream.write(prompt)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            try:
                Path(name).unlink()
            except FileNotFoundError:
                pass
            raise
        return Path(name)

    def _run_pinned(self, request: ModelRequest, **options) -> ModelExecutionResult:
        if not isinstance(request, ModelRequest):
            return super()._run_pinned(request, **options)
        # Every call names its conversation, so the CLI can delete it after (Grok has no option not to keep it).
        session = str(uuid.uuid4())
        _grok_call.session = session
        _grok_call.launched = False
        try:
            return super()._run_pinned(request, **options)
        finally:
            _grok_call.session = None
            # Source182 triage: a call stopped before its command was built never started the CLI, so there is
            # nothing to delete; and a cleanup error never replaces the call's own result or error.
            try:
                if _grok_call.launched:
                    # Once per process, after a real launch (a refused call starts no CLI; off the call path), and
                    # before this call records its own id, which the sweep would otherwise queue a second time.
                    self._queue_delete(session, request)
            except Exception:
                pass

    def _queue_delete(self, session: str, request: ModelRequest) -> None:
        """Source187: the background deleter has the CLI delete this conversation; the call returns now."""
        with _grok_sessions_lock:
            self._record_left(session, keep=True)
            _start_grok_deleter()
        try:
            _grok_delete_queue.put_nowait((self, session, request))
        except queue.Full:
            self._finish_delete(session, request)

    def _finish_delete(self, session: str, request: ModelRequest) -> None:
        try:
            deleted = self._delete_session(session, request)
        except Exception:
            deleted = False
        with _grok_sessions_lock:
            self._record_left(session, keep=not deleted)
            retries = _grok_delete_state.setdefault("retry", {}).setdefault(str(self.scratch_root), {})
            if deleted:
                retries.pop(session, None)
            else:
                retries[session] = time.monotonic() + GROK_DELETE_RETRY_SECONDS

    def _record_left(self, session: str, *, keep: bool) -> None:
        """Caller holds the lock. Ids not yet confirmed deleted, in AR's own scratch folder; never the CLI's home."""
        root = str(self.scratch_root)
        left = _grok_delete_state["left"].setdefault(root, set())
        (left.add if keep else left.discard)(session)
        try:
            target = Path(root) / GROK_DELETE_RECORD
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(sorted(left)), encoding="utf-8")
            os.replace(temporary, target)
        except OSError:
            pass

    def _sweep_delete_record(self, request: ModelRequest) -> None:
        """Once per process and scratch folder: queue the deletes a stopped process recorded."""
        root = str(self.scratch_root)
        with _grok_sessions_lock:
            if root in _grok_delete_state["swept"]:
                retries = _grok_delete_state.get("retry", {}).get(root, {})
                session = next((key for key, due in retries.items() if due <= time.monotonic()), None)
                if session:
                    try:
                        _grok_delete_queue.put_nowait((self, session, request))
                    except queue.Full:
                        return
                    del retries[session]
                return
            _grok_delete_state["swept"].add(root)
            try:
                recorded = json.loads((Path(root) / GROK_DELETE_RECORD).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                recorded = []
            recorded = [value for value in recorded if isinstance(value, str)
                        and re.fullmatch(r"[0-9a-f-]{36}", value)] if isinstance(recorded, list) else []
            _grok_delete_state["left"].setdefault(root, set()).update(recorded)
            if recorded:
                _start_grok_deleter()
        for session in recorded:
            try:
                _grok_delete_queue.put_nowait((self, session, request))
            except queue.Full:
                break  # The rest stay recorded for the next start.

    def _delete_session(self, session: str, request: ModelRequest) -> bool:
        """Source173: the CLI deletes its own conversation by id. AR never opens, lists or removes a file in its home."""
        started = time.monotonic()
        from .native_cli_retention import cli_login_use, grok_profile_use
        try:
            # Source291 (auditor's batched list): under the same profile lease as a call, so retention can't run
            # beside it, and under the same process owner, so a slow delete's whole tree ends at its limit.
            home = self.environment.get("GROK_HOME")
            # Source292: never beside a Grok job on this login (its token may refresh); retried later if one runs.
            with grok_profile_use(home), cli_login_use(home, exclusive=False, wait=False):
                done = _run_housekeeping_process(
                    [self.executable, "sessions", "delete", session], stdin_bytes=b"",
                    cwd=self._execution_workspace(request), environment=self.environment,
                    timeout_seconds=GROK_SESSION_DELETE_SECONDS, cancellation=None,
                    contain_process_tree=self.process_group_recovery_supported)
            deleted = done.returncode == 0
        except (OSError, subprocess.SubprocessError, ModelProviderError):
            deleted = False  # BlockingIOError (maintenance running) included: it stays recorded for later.
        if self.operation_log is not None:
            try:
                self.operation_log.emit(
                    level='INFO' if deleted else 'WARNING', event_type='native_cli.cache_session.deleted',
                    component='model.native_cli', message='Grok deleted the conversation this call used.'
                    if deleted else 'Grok did not confirm deleting the conversation this call used.',
                    correlation={'request_id': request.request_id},
                    details={'provider': 'grok', 'deleted': deleted,
                             'seconds': round(time.monotonic() - started, 3)},
                    outcome='completed' if deleted else 'failed', durable=False)
            except Exception:
                pass  # Diagnostic delivery cannot change the call's result.
        return deleted

    def _command(self, request: ModelRequest, prompt_path: Path | None) -> list[str]:
        if prompt_path is None:
            raise ModelProviderError("cli_start_failed", "Grok prompt file is missing")
        workspace_argument = _native_cli_path_argument(
            self.executable, self._execution_workspace(request)
        )
        prompt_argument = _native_cli_path_argument(self.executable, prompt_path)
        command = [
            self.executable,
            "--cwd",
            workspace_argument,
            "--prompt-file",
            prompt_argument,
            "--output-format",
            "streaming-json",
            "--sandbox",
            "read-only",
            "--permission-mode",
            "plan",
            # AR supplies current per-agent history. Native cross-session memory
            # must never inject a second, profile-wide conversation into it.
            "--no-memory",
            "--no-subagents",
            "--disable-web-search",
            "--disallowed-tools",
            ",".join(GROK_BUILT_IN_TOOLS),
            # Plan permissions and --no-plan are mutually exclusive in Grok.
            # Keep the restrictive permission mode and native-tool guards.
            "--verbatim",
        ]
        if self.route.model != CONFIGURED_DEFAULT_MODEL:
            command.extend(["--model", self.route.model])
        if self._reasoning_effort is not None:
            command.extend(["--reasoning-effort", self._reasoning_effort])
        # AR runs the tool loop. A host-mediated exchange is one model turn, as the Claude worker's is.
        turns = self.max_turns if self.max_turns is not None else (1 if self.host_only_exchange else None)
        if turns is not None:
            command.extend(["--max-turns", str(turns)])
        response_schema = _grok_tool_response_schema(request, fixed_fields=True) or self._review_schema(request)
        if response_schema is None and request.require_json_object:
            # Native no-tool reviews need the same JSON-only wire constraint.
            # The ordinary strict review validator still checks the verdict.
            response_schema = '{"type":"object"}'
        if response_schema is not None:
            command.extend(["--json-schema", response_schema])
        session = getattr(_grok_call, "session", None)
        if session is not None:
            command[1:1] = ["--session-id", session]  # Source173: a new conversation under the stage's id.
            self._sweep_delete_record(request)
            with _grok_sessions_lock:
                self._record_left(session, keep=True)
            _grok_call.launched = True  # Source182: from here the CLI may start and hold that conversation.
        return command

    def _parse(self, process: _CapturedProcess) -> _ParsedCliResult:
        return _grok_result(process, self.route.model)


class AntigravityCliModelAdapter(NativeCliModelAdapter):
    """Headless Google Antigravity CLI (``agy``) adapter — own-tools harness ONLY.

    Antigravity ToS permits running the unmodified ``agy`` CLI harness headlessly
    and extending it with MCP servers (AR's stdio tool bridge), while forbidding
    raw model-proxy usage outside its own harness. Direct brain-mode execution
    therefore fails closed here; all work runs through ``cli_job_runner``.
    """

    provider_name = "antigravity"
    login_environment_name = None
    own_tools_only = True

    def __init__(
        self,
        *,
        model: str = CONFIGURED_DEFAULT_MODEL,
        executable: str | Path = "agy",
        workspace_root: str | Path,
        scratch_root: str | Path,
        timeout_seconds: float = 300,
        environment: Mapping[str, str] | None = None,
        mcp_executable: str | Path | None = None,
        reasoning_effort: str | None = None,
        operation_log: OperationDebugLog | None = None,
        managed_cli_state_root: str | Path | None = None,
    ) -> None:
        if reasoning_effort is not None and (
            not isinstance(reasoning_effort, str)
            or reasoning_effort not in {"default", "low", "medium", "high", "xhigh", "max"}
        ):
            raise ValueError("reasoning_effort must be low, medium, high, xhigh, max, or None")
        self._reasoning_effort = None if reasoning_effort == "default" else sent_reasoning(reasoning_effort)
        self.effort_sent = self._reasoning_effort or "cli-default"
        super().__init__(
            ModelRoute(
                "google.antigravity-cli",
                "https://antigravity.google/cli",
                model,
                "remote_allowed",
            ),
            executable=executable,
            workspace_root=workspace_root,
            scratch_root=scratch_root,
            timeout_seconds=timeout_seconds,
            environment=environment,
            mcp_executable=mcp_executable,
            operation_log=operation_log,
            managed_cli_state_root=managed_cli_state_root,
        )

    def _run_pinned(self, request: ModelRequest, **options) -> ModelExecutionResult:
        del request, options
        raise ModelProviderError(
            "provider_unavailable",
            "Antigravity runs only in own-tools mode with its own CLI harness; "
            "brain-mode proxy execution is disabled.",
        )

    def _command(self, request: ModelRequest, prompt_path: Path | None) -> list[str]:
        del request, prompt_path
        raise ModelProviderError(
            "provider_unavailable",
            "Antigravity runs only in own-tools mode with its own CLI harness; "
            "brain-mode proxy execution is disabled.",
        )

    def _parse(self, process: _CapturedProcess) -> _ParsedCliResult:
        del process
        raise ModelProviderError(
            "provider_unavailable",
            "Antigravity runs only in own-tools mode with its own CLI harness; "
            "brain-mode proxy execution is disabled.",
        )


__all__ = [
    "AntigravityCliModelAdapter",
    "CONFIGURED_DEFAULT_MODEL",
    "CodexCliModelAdapter",
    "DEFAULT_CLI_REASONING",
    "GrokCliModelAdapter",
    "NativeCliModelAdapter",
    "NativeProcessObserver",
    "MAX_NATIVE_CLI_STDERR_BYTES",
    "MAX_NATIVE_CLI_STDOUT_BYTES",
]
