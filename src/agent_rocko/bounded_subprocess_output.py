"""Restart-safe bounded log files for long-lived private subprocesses."""

from __future__ import annotations

import errno
import os
import stat
import threading
from pathlib import Path
from typing import IO


DEFAULT_MAX_SUBPROCESS_LOG_BYTES = 64 * 1024 * 1024
DEFAULT_SUBPROCESS_LOG_ARCHIVES = 4
MAX_SUBPROCESS_LOG_BYTES = 1024 * 1024 * 1024
MAX_SUBPROCESS_LOG_ARCHIVES = 16


class BoundedSubprocessOutputError(RuntimeError):
    """The bounded output owner cannot preserve its filesystem invariants."""


class BoundedSubprocessLogFile:
    """Own a bounded append-only child log without putting a pipe in its path.

    The child writes directly to a regular file, so it does not block on a
    failed reader and can survive a control-plane restart.  A lightweight
    monitor retains the newest bounded window and truncates the same inode;
    an inherited ``O_APPEND`` descriptor therefore continues at byte zero.
    Rotation errors are reported through :meth:`status` but never terminate
    the child process.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        max_file_bytes: int = DEFAULT_MAX_SUBPROCESS_LOG_BYTES,
        retained_archives: int = DEFAULT_SUBPROCESS_LOG_ARCHIVES,
        check_interval_seconds: float = 5.0,
    ) -> None:
        if not isinstance(max_file_bytes, int) or isinstance(max_file_bytes, bool):
            raise TypeError("max_file_bytes must be an integer")
        if not 4_096 <= max_file_bytes <= MAX_SUBPROCESS_LOG_BYTES:
            raise ValueError("max_file_bytes is outside its supported range")
        if not isinstance(retained_archives, int) or isinstance(
            retained_archives, bool
        ):
            raise TypeError("retained_archives must be an integer")
        if not 1 <= retained_archives <= MAX_SUBPROCESS_LOG_ARCHIVES:
            raise ValueError("retained_archives is outside its supported range")
        if (
            isinstance(check_interval_seconds, bool)
            or not isinstance(check_interval_seconds, (int, float))
            or not 0.1 <= float(check_interval_seconds) <= 60
        ):
            raise ValueError("check_interval_seconds must be within [0.1, 60]")
        self.path = Path(path).resolve(strict=False)
        self.max_file_bytes = max_file_bytes
        self.retained_archives = retained_archives
        self.check_interval_seconds = float(check_interval_seconds)
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._rotation_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error: str | None = None
        self._rotations = 0

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def status(self) -> dict[str, int | str | bool | None]:
        with self._lock:
            try:
                current_bytes = self.path.stat().st_size if self.path.exists() else 0
            except OSError:
                current_bytes = -1
            return {
                "running": self.running,
                "max_file_bytes": self.max_file_bytes,
                "retained_archives": self.retained_archives,
                "current_bytes": current_bytes,
                "rotations": self._rotations,
                "last_error": self._last_error,
            }

    def open_for_child(self) -> IO[bytes]:
        """Open the exact append target that may be inherited by a child."""

        with self._rotation_lock:
            self._prepare_path()
            if self.path.exists() and self.path.stat().st_size > self.max_file_bytes:
                self._retain_and_truncate()
            return self.path.open("ab", buffering=0)

    def start(self) -> None:
        with self._lifecycle_lock, self._lock:
            if self.running:
                return
            self._prepare_path()
            self._stop.clear()
            thread = threading.Thread(
                target=self._run,
                name=f"ar-log-bound-{self.path.stem[:48]}",
                daemon=True,
            )
            # Assign only a started thread: a failed start (thread exhaustion)
            # must not leave stop() trying to join a thread that never ran.
            thread.start()
            self._thread = thread

    def stop(self, *, timeout_seconds: float = 2.0) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 <= float(timeout_seconds) <= 30
        ):
            raise ValueError("timeout_seconds must be within [0, 30]")
        with self._lifecycle_lock:
            self._stop.set()
            thread = self._thread
            if thread is None:
                return
            if thread is threading.current_thread():
                raise BoundedSubprocessOutputError(
                    "bounded subprocess log monitor cannot join itself"
                )
            thread.join(float(timeout_seconds))
            if thread.is_alive():
                raise BoundedSubprocessOutputError(
                    "bounded subprocess log monitor survived shutdown"
                )
            with self._lock:
                if self._thread is thread:
                    self._thread = None

    def start_best_effort(self) -> bool:
        """Start the monitor for an adopted child; a failure only leaves it unbounded."""

        try:
            self.start()
        except (RuntimeError, OSError) as error:
            # RuntimeError covers BoundedSubprocessOutputError and a thread
            # that cannot start under resource pressure.
            with self._lock:
                self._last_error = f"{type(error).__name__}: {str(error)[:512]}"
            return False
        return True

    def stop_best_effort(self, *, timeout_seconds: float = 2.0) -> bool:
        """Stop the monitor during worker shutdown without raising."""

        try:
            self.stop(timeout_seconds=timeout_seconds)
        except BoundedSubprocessOutputError as error:
            with self._lock:
                self._last_error = f"{type(error).__name__}: {str(error)[:512]}"
            return False
        return True

    def check_now(self) -> bool:
        """Apply one size check; return whether the file was rotated."""

        try:
            with self._rotation_lock:
                self._prepare_path()
                if not self.path.exists() or self.path.stat().st_size <= self.max_file_bytes:
                    return False
                self._retain_and_truncate()
                return True
        except (OSError, BoundedSubprocessOutputError) as error:
            with self._lock:
                self._last_error = f"{type(error).__name__}: {str(error)[:512]}"
            return False

    def _prepare_path(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise BoundedSubprocessOutputError("output root must be a real directory")
        for candidate in (self.path, *self._archive_paths(), self._temporary_path):
            if not candidate.exists() and not candidate.is_symlink():
                continue
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise BoundedSubprocessOutputError(
                    "output file set must contain only regular files"
                )

    @property
    def _temporary_path(self) -> Path:
        return self.path.with_name(f".{self.path.name}.rotation.tmp")

    def _archive_paths(self) -> tuple[Path, ...]:
        return tuple(
            self.path.with_name(f"{self.path.name}.{index}")
            for index in range(1, self.retained_archives + 1)
        )

    def _retain_and_truncate(self) -> None:
        size = self.path.stat().st_size
        start = max(0, size - self.max_file_bytes)
        temporary = self._temporary_path
        archive_error = None
        try:
            with self.path.open("rb") as source, temporary.open("wb") as target:
                source.seek(start)
                remaining = self.max_file_bytes
                while remaining:
                    chunk = source.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    target.write(chunk)
                    remaining -= len(chunk)
                target.flush()
                os.fsync(target.fileno())
        except OSError as error:
            if error.errno not in (errno.ENOSPC, errno.EDQUOT):
                raise
            temporary.unlink(missing_ok=True)
            archive_error = f"{type(error).__name__}: log archive skipped: {str(error)[:512]}"
        else:
            archives = self._archive_paths()
            archives[-1].unlink(missing_ok=True)
            for index in range(len(archives) - 1, 0, -1):
                prior = archives[index - 1]
                if prior.exists():
                    os.replace(prior, archives[index])
            os.replace(temporary, archives[0])
        with self.path.open("r+b", buffering=0) as output:
            output.truncate(0)
            os.fsync(output.fileno())
        with self._lock:
            self._rotations += 1
            self._last_error = archive_error

    def _run(self) -> None:
        while not self._stop.wait(self.check_interval_seconds):
            self.check_now()


__all__ = [
    "BoundedSubprocessLogFile",
    "BoundedSubprocessOutputError",
    "DEFAULT_MAX_SUBPROCESS_LOG_BYTES",
    "DEFAULT_SUBPROCESS_LOG_ARCHIVES",
]
