"""storage1: one free-space check before a download that can be large.

`require_free(path, needed_bytes)` compares what a download still needs with the free space of the file system the
download lands on (the nearest existing folder of `path`), plus a fixed safety margin, and refuses in plain words.

What it can see and what it cannot: inside the distro it sees the guest file systems (the app disk, the models disk,
the runtime disk). Each of those is a dynamic disk file on a Windows drive, and a dynamic disk file can show more free
space inside than the Windows drive really has. That drive's free space is not visible from here. Adding it later:
the guardian (or a WSL drive mount such as /mnt/e, where enabled) reports the drive's free bytes, and this function
checks both numbers.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

# A fixed margin kept free after a download, so a full disk never stops the app's own records and logs. It becomes a
# setting when the owner decides the "how much to keep" settings; until then this one constant is the rule.
DOWNLOAD_SAFETY_MARGIN_BYTES = 2 * 1024**3
# What a download of unknown size is assumed to need at least.
UNKNOWN_SIZE_MINIMUM_BYTES = 1024**3


class NotEnoughDiskSpace(RuntimeError):
    """A download was refused before it started: the disk it lands on has too little free space."""

    def __init__(self, message: str, *, needed_bytes: int, free_bytes: int, path: str) -> None:
        super().__init__(message)
        self.public_message = message
        self.needed_bytes = needed_bytes
        self.free_bytes = free_bytes
        self.path = path


def size_words(value: int) -> str:
    """Bytes as a short plain size (binary units, as the pages show them)."""
    amount, unit = float(value), "bytes"
    for name in ("KiB", "MiB", "GiB", "TiB"):
        if amount < 1024:
            break
        amount, unit = amount / 1024, name
    return f"{value} bytes" if unit == "bytes" else f"{amount:.1f} {unit}"


def _existing(path: Path) -> Path:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return path


def require_free(path, needed_bytes: int | None, *, what: str = "This download",
                 margin_bytes: int = DOWNLOAD_SAFETY_MARGIN_BYTES, error: type = NotEnoughDiskSpace) -> int:
    """Refuse unless the file system holding `path` has `needed_bytes` plus the margin free. `error` is
    NotEnoughDiskSpace or a caller's subclass of it, so each caller's own error handling still applies.
    `needed_bytes` None means the size is unknown: UNKNOWN_SIZE_MINIMUM_BYTES is assumed. Returns the free bytes.
    A file system that cannot be read is not a refusal: the download's own checks still apply."""
    needed = UNKNOWN_SIZE_MINIMUM_BYTES if needed_bytes is None else max(int(needed_bytes), 0)
    where = _existing(Path(os.path.abspath(os.fspath(path))))
    try:
        free = shutil.disk_usage(where).free
    except OSError:
        return -1
    if free < needed + margin_bytes:
        size = (f"needs {size_words(needed)}" if needed_bytes is not None
                else f"has no known size, so at least {size_words(needed)} is assumed")
        raise error(
            f"{what} {size}, plus {size_words(margin_bytes)} kept free for Agent Rocko's own records, but the disk "
            f"it goes to ({where}) has only {size_words(free)} free. Free some space (Settings > System > Storage "
            f"cleanup preview shows what is there) and try again.",
            needed_bytes=needed, free_bytes=free, path=str(where))
    return free
