"""Handle-based identity and containment checks for destructive model operations."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat


class ChangedModel(ValueError):
    def __init__(self):
        super().__init__("The file on disk is not the downloaded one, or its links changed. Review removal again.")


def _windows_open(path, *, directory=False):
    import _winapi
    import msvcrt

    # OPEN_REPARSE_POINT opens a substituted link itself. A directory handle
    # denies rename/delete; a file handle permits our checked unlink but no writers.
    flags = 0x00200000 | (0x02000000 if directory else 0)
    handle = _winapi.CreateFile(str(path), _winapi.FILE_GENERIC_READ,
                                3 if directory else 5, 0, 3, flags, 0)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise


def _handle_path(fd):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        name = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetFinalPathNameByHandleW(
            wintypes.HANDLE(msvcrt.get_osfhandle(fd)), name, len(name), 0)
        if not 0 < length < len(name):
            raise ChangedModel()
        path = name.value.removeprefix("\\\\?\\")
        return Path("\\\\" + path[4:] if path.startswith("UNC\\") else path)
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


@contextmanager
def anchored_directory(root, path):
    if not path.is_relative_to(root) or path.resolve(strict=True) != path:
        raise ChangedModel()
    fd = (_windows_open(path, directory=True) if os.name == "nt" else
          os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
    try:
        if _handle_path(fd) != path or not os.path.samestat(os.fstat(fd), path.lstat()):
            raise ChangedModel()
        yield path if os.name == "nt" else Path(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)


def _content_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class VerifiedModelFile:
    def __init__(self, path, anchored, stream, info, digest, check_active):
        self.path, self.anchored, self.stream, self.info = path, anchored, stream, info
        self.digest, self.check_active = digest, check_active
        self.verified_ctime = None
        self.unlinked = False

    def check(self, *, links=None):
        fd = self.stream.fileno()
        current = os.fstat(fd)
        if (_handle_path(fd) != self.path or self.path.resolve(strict=True) != self.path
                or not os.path.samestat(current, self.anchored.lstat())
                or _content_identity(current) != _content_identity(self.info)
                or (links is not None and current.st_nlink != links)):
            raise ChangedModel()
        return current

    def change_time(self, info):
        if os.name != "nt":
            return info.st_ctime_ns
        # On Windows Python's st_ctime may be creation time. FILE_BASIC_INFO
        # holds the actual change time in its fourth LARGE_INTEGER.
        import ctypes
        from ctypes import wintypes
        import msvcrt
        basic = (ctypes.c_int64 * 5)()
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(self.stream.fileno()))
        if not ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 0, basic, ctypes.sizeof(basic)):
            raise ChangedModel()
        return basic[3]

    def check_verified(self, *, links=None):
        info = self.check(links=links)
        if self.change_time(info) != self.verified_ctime:
            raise ChangedModel()
        return info

    def verify_content(self):
        before = self.check()
        change_time = self.change_time(before)
        if self.verified_ctime == change_time:
            return
        self.stream.seek(0)
        checksum = hashlib.sha256()
        while chunk := self.stream.read(4 * 1024 * 1024):
            self.check_active()
            checksum.update(chunk)
        after = self.check()
        if (checksum.hexdigest() != self.digest or change_time != self.change_time(after)
                or before.st_nlink != after.st_nlink):
            raise ChangedModel()
        self.verified_ctime = change_time

    def unlink(self, path, *, links=1):
        if path != self.path:
            raise ChangedModel()
        self.check_verified(links=links)
        self.anchored.unlink()
        self.unlinked = True
        self.stream.close()


@contextmanager
def open_model_file(root, path, size, digest, *, check_active=lambda: None):
    with anchored_directory(root, path.parent) as directory:
        anchored = directory / path.name
        fd = (_windows_open(anchored) if os.name == "nt" else
              os.open(anchored, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or not info.st_ino or info.st_size != size
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ChangedModel()
            file = VerifiedModelFile(path, anchored, stream, info, digest, check_active)
            file.check()
            yield file
