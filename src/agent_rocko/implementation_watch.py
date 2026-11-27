"""Nonblocking invalidation of a published source snapshot. Never consume an event on a query."""
import ctypes
import os
import select
import sys


class SourceWatch:
    def __init__(self, root, database):
        self.handle = None
        self.api = None
        if database.is_relative_to(root):
            return  # SQLite sidecars would signal the index's own reads and writes.
        if sys.platform.startswith("linux"):
            self.api = ctypes.CDLL(None, use_errno=True)
            fd = self.api.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd >= 0:
                self.handle = fd
        elif os.name == "nt":
            from ctypes import wintypes
            self.api = ctypes.WinDLL("kernel32", use_last_error=True)
            first = self.api.FindFirstChangeNotificationW
            first.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
            first.restype = wintypes.HANDLE
            self.api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            self.api.FindCloseChangeNotification.argtypes = (wintypes.HANDLE,)
            # File/directory names, attributes, size and last write. Reads generate no signal.
            handle = first(str(root), True, 0x1F)
            if handle != ctypes.c_void_p(-1).value:
                self.handle = handle

    def directory(self, path):
        if self.handle is not None and os.name == "posix":
            # Writes, metadata changes, moves, creates, deletes and loss of a watched directory.
            if self.api.inotify_add_watch(self.handle, os.fsencode(path), 0xFCE) < 0:
                self.close()

    def changed(self):
        if self.handle is None:
            return False
        if os.name == "nt":
            return self.api.WaitForSingleObject(self.handle, 0) != 258  # WAIT_TIMEOUT
        poll = select.poll()
        poll.register(self.handle, select.POLLIN)
        return bool(poll.poll(0))

    def close(self):
        if self.handle is not None:
            if os.name == "nt":
                self.api.FindCloseChangeNotification(self.handle)
            else:
                os.close(self.handle)
            self.handle = None

    def __del__(self):
        self.close()
