"""Bounded diagnostic tails for exact supervisor/registry-owned Speech logs."""

import os
from pathlib import Path
import re
import stat

from .operation_debug_log import activity_text

MAX_TAIL_BYTES = 64 * 1024


def read_speech_log(path: Path, lines: int = 200) -> dict:
    if isinstance(lines, bool) or not isinstance(lines, int) or not 1 <= lines <= 500:
        raise ValueError("lines must be between 1 and 500")
    try:
        if path.is_symlink():
            raise ValueError("Speech log must be an owned regular file")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                             getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return {"exists": False, "lines": [], "truncated": False}
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Speech log must be an owned regular file")
        offset = max(0, info.st_size - MAX_TAIL_BYTES)
        stream.seek(offset)
        data = stream.read(MAX_TAIL_BYTES)
    # Discard a partial leading line (which may be the middle of a credential).
    if offset:
        data = data.partition(b"\n")[2]
    decoded = data.decode("utf-8", errors="replace").splitlines()
    result = []
    for line in decoded[-lines:]:
        # Standard AR inline redaction plus token-shaped values found in SDK logs.
        line = re.sub(r"\b(?:hf_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9_-]{10,})\b", "[REDACTED]", line)
        result.append(activity_text(line))
    return {"exists": True, "lines": result, "truncated": bool(offset or len(decoded) > lines)}


def prune_worker_logs(root: Path, keep: int = 50) -> int:
    """Prune retired log families, including rotations left by older cleanup."""
    families = {}
    for path in root.glob("worker_*.log*"):
        match = re.fullmatch(r"(worker_[A-Za-z0-9_-]+\.log)(?:\.[1-9][0-9]*)?", path.name)
        if match is None or not stat.S_ISREG(path.lstat().st_mode):
            continue
        families.setdefault(match[1], []).append(path)
    bases = sorted((root / name for name in families if (root / name).is_file()),
                   key=lambda path: path.stat().st_mtime, reverse=True)
    retained = {path.name for path in bases[:keep]}
    removed = 0
    for name, files in families.items():
        if name in retained:
            continue
        for path in files:
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed
