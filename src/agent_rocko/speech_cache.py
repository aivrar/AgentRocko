"""Review only disposable Speech caches, while the supervisor holds quiescence.

No home, model, configuration, state, log, output or package-cache directory is
included. Incomplete or linked trees cannot produce an executable review.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import time

from .log_failure_note import note_failure

DIRECTORIES = ("tmp", "numba", "triton", "cuda", "torchinductor", "matplotlib")
MAX_ENTRIES = 20_000
SCAN_SECONDS = 10


def _info(path: Path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Speech cache contains a link; cleanup was not authorized")
    # Source352: a socket or a named pipe holds no data (a killed worker leaves its socket in tmp), and this cleanup
    # runs only while the supervisor holds quiescence, so none is in use. Each is a disposable 0-byte entry of the
    # review, identity-checked and removed like a file. Devices and anything else unknown still refuse.
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
            or stat.S_ISSOCK(info.st_mode) or stat.S_ISFIFO(info.st_mode)):
        raise ValueError("Speech cache contains a special file")
    if not stat.S_ISDIR(info.st_mode) and getattr(info, "st_nlink", 1) > 1:
        raise ValueError("Speech cache contains a link; cleanup was not authorized")
    return info


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _scan(cache_root: Path):
    root = cache_root / "tts"
    # Check all existing parents too, before traversing any candidate tree.
    for parent in reversed((root, *root.parents)):
        if parent.exists() or parent.is_symlink():
            if not stat.S_ISDIR(_info(parent).st_mode):
                raise ValueError("Speech cache parent is not a directory")
    deadline = time.monotonic() + SCAN_SECONDS
    rows, directories = [], []
    counts = {name: {"category": name, "files": 0, "bytes": 0} for name in DIRECTORIES}
    visited = 0
    for name in DIRECTORIES:
        pending = [root / name]
        while pending:
            path = pending.pop()
            visited += 1
            if visited > MAX_ENTRIES or time.monotonic() > deadline:
                raise ValueError("Speech cache scan is incomplete; nothing was deleted")
            try:
                info = _info(path)
            except FileNotFoundError:
                if path == root / name:
                    continue
                raise ValueError("Speech cache changed during inspection") from None
            relative = path.relative_to(root).as_posix()
            if path == root / name and not stat.S_ISDIR(info.st_mode):
                raise ValueError("Speech cache category is not a directory")
            if stat.S_ISDIR(info.st_mode):
                directories.append(relative)
                with os.scandir(path) as entries:
                    for entry in entries:
                        if visited + len(pending) >= MAX_ENTRIES:
                            raise ValueError("Speech cache scan is incomplete; nothing was deleted")
                        pending.append(Path(entry.path))
            else:
                rows.append((relative, _identity(info)))
                counts[name]["files"] += 1
                counts[name]["bytes"] += info.st_size
    rows.sort()
    digest = hashlib.sha256(json.dumps([str(root), rows, sorted(directories)], separators=(",", ":")).encode()).hexdigest()
    return root, rows, directories, list(counts.values()), digest


def maintain_speech_cache(cache_root: Path, *, review_id: str | None = None) -> dict:
    """Caller must hold the lifecycle lock and verify no Speech process exists."""
    root, rows, directories, categories, token = _scan(cache_root)
    if review_id is None:
        return {"schema_version": 1, "review_id": token, "categories": categories,
                "files": len(rows), "reclaimable_bytes": sum(c["bytes"] for c in categories),
                "scan_complete": True, "mutates": False, "requires_stopped_runtime": True}
    if not isinstance(review_id, str) or review_id != token:
        raise ValueError("Speech cache changed; review cleanup again")
    removed, freed, failed = 0, 0, 0
    for relative, identity in rows:
        path = root / relative
        try:
            for parent in (path.parent, *path.parent.parents):
                if not stat.S_ISDIR(_info(parent).st_mode):
                    raise ValueError("Speech cache parent changed")
                if parent == root:
                    break
            if _identity(_info(path)) != identity:
                raise ValueError("Speech cache file changed")
            path.unlink()
            removed += 1
            freed += identity[3]
        except (OSError, ValueError) as error:
            note_failure("speech.cache_cleanup_file_failed",
                         "A Speech cache file could not be removed during cleanup, so its space was not freed.",
                         component="speech_cache", error=error, code="speech.cache_file_not_removed",
                         correlation={"file": hashlib.sha256(relative.encode("utf-8", "replace")).hexdigest()[:16]})
            failed += 1
    # Remove only empty, reviewed directories; never recursively delete a tree.
    for relative in sorted(directories, key=lambda s: s.count("/"), reverse=True):
        path = root / relative
        try:
            if stat.S_ISDIR(_info(path).st_mode):
                path.rmdir()
        except (OSError, ValueError):
            pass
    return {"schema_version": 1, "deleted_files": removed, "freed_bytes": freed,
            "failed_files": failed, "complete": failed == 0, "preserved_site_data": True}
