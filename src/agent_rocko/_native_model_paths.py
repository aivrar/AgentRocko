"""Local path handling for read-only inspection and exclusive GGUF publication."""

from contextlib import ExitStack, contextmanager
from pathlib import Path, PureWindowsPath
import os
import stat
import uuid


def local_path(path: Path, *, off_c_drive: bool = False) -> Path:
    path = Path(path)
    windows = PureWindowsPath(path)
    if ".." in path.parts or (os.name == "nt" and ".." in windows.parts):
        raise ValueError("Parent traversal is not supported")
    path = path.absolute()
    if off_c_drive:
        parts = tuple(part.casefold() for part in path.parts)
        windows_mount = parts[1:3] in {("mnt", "c"), ("host_mnt", "c"), ("cygdrive", "c")}
        if (
            windows.drive.casefold() == "c:"
            or path.drive.casefold() == "c:"
            or any(part.startswith("c:") for part in parts)
            or windows_mount
        ):
            raise ValueError("This operation requires a location off the C: drive")
    if os.name == "nt":
        if not path.drive or len(path.drive) != 2 or (windows.drive and not windows.root):
            raise ValueError("Use a local Windows drive path")
        if any(":" in part or part.endswith((".", " ")) for part in path.parts[1:]):
            raise ValueError("Unsupported Windows path component")
    elif windows.drive and not Path(windows.drive).is_absolute():
        raise ValueError("Use the local mount path for a Windows drive")
    return path


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


@contextmanager
def _windows_directory(path: Path):
    # Opening the directory itself and withholding write/delete sharing keeps
    # it in place during path-based operations on platforms without openat.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_handle = kernel.CreateFileW
    open_handle.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    open_handle.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    share_read, open_existing = 1, 3
    backup_semantics, open_reparse_point = 0x02000000, 0x00200000
    handle = open_handle(
        str(path), 0, share_read, None, open_existing, backup_semantics | open_reparse_point, None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = path.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Expected a directory without symbolic links or reparse points")
        yield _Directory(path, None)
    finally:
        close_handle(handle)


class _Directory:
    def __init__(self, path: Path, fd: int | None):
        self.path = path
        self.fd = fd

    def _location(self, name: str) -> str | Path:
        return self.path / name if self.fd is None else name

    def stat(self, name: str) -> os.stat_result:
        return os.lstat(self._location(name), dir_fd=self.fd)

    def open(self, name: str, flags: int, mode: int = 0o600) -> int:
        flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        return os.open(self._location(name), flags, mode, dir_fd=self.fd)

    @contextmanager
    def child(self, name: str):
        path = self.path / name
        if os.name == "nt":
            with _windows_directory(path) as directory:
                yield directory
            return
        fd = self.open(name, os.O_RDONLY | os.O_DIRECTORY)
        try:
            yield _Directory(path, fd)
        finally:
            os.close(fd)

    @contextmanager
    def private_staging_directory(self):
        name = f".gguf-stage-{uuid.uuid4().hex}"
        os.mkdir(self._location(name), 0o700, dir_fd=self.fd)
        try:
            with self.child(name) as staging:
                yield staging
        finally:
            os.rmdir(self._location(name), dir_fd=self.fd)

    def unlink(self, name: str) -> None:
        os.unlink(self._location(name), dir_fd=self.fd)

    def publish(self, name: str, destination: "_Directory", filename: str) -> None:
        # A hard link publishes a complete file and fails if any entry already
        # occupies the destination, including a dangling symbolic link.
        os.link(
            self._location(name), destination._location(filename),
            src_dir_fd=self.fd, dst_dir_fd=destination.fd, follow_symlinks=False,
        )

    @contextmanager
    def regular_file(self, name: str):
        before = self.stat(name)
        if not is_regular_file(before):
            raise ValueError("Expected a regular file without symbolic links")
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
        fd = self.open(name, flags)
        with os.fdopen(fd, "rb") as handle:
            after = os.fstat(handle.fileno())
            visible = self.stat(name)
            if not is_regular_file(after) or not is_regular_file(visible) or not (
                os.path.samestat(before, after) and os.path.samestat(visible, after)
            ):
                raise ValueError("Input file changed while it was opened")
            yield handle


@contextmanager
def open_directory(path: Path):
    with ExitStack() as stack:
        directory = _Directory(Path(path.anchor), None)
        directory = stack.enter_context(directory.child(""))
        for part in path.parts[1:]:
            directory = stack.enter_context(directory.child(part))
        yield directory


def is_regular_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not _is_link(info)


@contextmanager
def open_regular_file(path: Path):
    with open_directory(path.parent) as parent, parent.regular_file(path.name) as handle:
        yield handle
