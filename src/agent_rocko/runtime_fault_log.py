"""Keep fatal Python traces across native service-log replacement on Linux."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from pathlib import Path
from typing import BinaryIO

MAX_ARCHIVED_TRACE_BYTES = 2 * 1024 * 1024
ARCHIVED_TRACE_COUNT = 3


def _open_regular(path: Path, flags: int) -> int:
    descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("fatal trace files must be private regular files")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


class RuntimeFaultLog:
    """Own one trace descriptor and three bounded archives, without a reader thread.

    Empty clean-run logs do not displace previous fault evidence. The caller must
    keep this owner alive for as long as faulthandler uses its file descriptor.
    """

    def __init__(self, log_root: Path) -> None:
        if os.name != "posix":
            raise RuntimeError("runtime fault logging requires the Linux service host")
        import fcntl

        self.stream: BinaryIO | None = None
        self._lock: int | None = None
        root = Path(log_root)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("fatal trace log root must be a real directory")
        directory = root / "python-faults"
        directory.mkdir(exist_ok=True, mode=0o700)
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("fatal trace directory must be a real directory")
        self.path = directory / "python-fault.log"
        archives = [directory / f"python-fault.log.{i}" for i in range(1, ARCHIVED_TRACE_COUNT + 1)]
        try:
            self._lock = _open_regular(directory / ".lock", os.O_CREAT | os.O_RDWR)
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for path in [self.path, *archives]:
                if path.exists() or path.is_symlink():
                    metadata = path.lstat()
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                        raise ValueError("fatal trace paths must be private regular files")
            descriptor = _open_regular(self.path, os.O_CREAT | os.O_RDWR)
            self.stream = os.fdopen(descriptor, "r+b", buffering=0)
            os.fchmod(self.stream.fileno(), 0o600)
            previous = os.fstat(self.stream.fileno())
            size = previous.st_size
            if size:
                try:
                    self.stream.seek(max(0, size - MAX_ARCHIVED_TRACE_BYTES))
                    tail = self.stream.read(MAX_ARCHIVED_TRACE_BYTES)
                    temporary_fd, temporary_name = tempfile.mkstemp(prefix=".fault-", dir=directory)
                    temporary = Path(temporary_name)
                    try:
                        with os.fdopen(temporary_fd, "wb") as saved:
                            saved.write(tail)
                            saved.flush()
                            os.utime(saved.fileno(), ns=(previous.st_atime_ns, previous.st_mtime_ns))
                            os.fsync(saved.fileno())
                        for index in range(ARCHIVED_TRACE_COUNT - 1, 0, -1):
                            if archives[index - 1].exists():
                                os.replace(archives[index - 1], archives[index])
                        os.replace(temporary, archives[0])
                        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                        try:
                            os.fsync(directory_fd)
                        finally:
                            os.close(directory_fd)
                    finally:
                        temporary.unlink(missing_ok=True)
                except OSError as error:
                    if error.errno not in (errno.ENOSPC, errno.EDQUOT):
                        raise
                    # Retry rotation on the next start and append any new fault output.
                    self.stream.seek(0, os.SEEK_END)
                    return
            self.stream.truncate(0)
            self.stream.seek(0)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            if self.stream is not None:
                self.stream.close()
                self.stream = None
        finally:
            if self._lock is not None:
                os.close(self._lock)
                self._lock = None

    def __enter__(self) -> RuntimeFaultLog:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
