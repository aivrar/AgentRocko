"""bridge_cache — disk-cache eviction policy.

A small, dependency-free LRU eviction module for the four on-disk caches
the bridge maintains:

  * ``cache/generated/`` — audiogen WAVs (~4-12 MB each, written every
    ``generate()`` / ``generate_random()`` call)
  * ``exports/``         — rendered videos (highly variable size)
  * ``cache/thumbnails/`` — JPEG frame previews (KB)
  * ``cache/waveforms/`` — JSON peak arrays (KB)

Each surface gets a ``CachePolicy`` describing its byte cap and file cap.
Eviction is invoked opportunistically (after every write) — there is no
background reaper thread, so eviction work is bounded by writes and adds
no idle cost.

Eviction strategy is straight LRU by access time (``st_atime``), falling
back to mtime if the filesystem doesn't update atime. We delete the
oldest files until both caps are satisfied. Best-effort: any unlink
failure is logged at DEBUG and does not raise.

Concurrency: eviction holds a per-policy lock so two threads can't both
recompute the size and double-evict. Reads are stat-only (cheap), so
holding the lock through eviction doesn't bottleneck anything.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from bridge_core import log
from bridge_reliability import env_int


@dataclass(frozen=True)
class CachePolicy:
    """Eviction policy for one cache directory.

    ``max_bytes`` and ``max_files`` are independent ceilings — eviction
    runs until *both* are satisfied. Set either to 0 to disable that
    dimension.
    """
    name: str            # for logging only
    directory: Path
    max_bytes: int       # 0 = unlimited
    max_files: int       # 0 = unlimited
    glob: str = "*"      # which files to consider (skip subdirs etc.)


_POLICY_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def _lock_for(name: str) -> threading.Lock:
    with _LOCKS_LOCK:
        lk = _POLICY_LOCKS.get(name)
        if lk is None:
            lk = threading.Lock()
            _POLICY_LOCKS[name] = lk
        return lk


def _file_age_key(p: Path) -> float:
    """Recency for LRU. Prefer atime; fall back to mtime."""
    try:
        st = p.stat()
    except OSError:
        return 0.0
    return float(getattr(st, "st_atime", 0.0)) or float(st.st_mtime)


def enforce(policy: CachePolicy) -> dict:
    """Evict oldest files until policy caps are satisfied.

    Returns a small dict suitable for logging (number of files removed,
    bytes freed, post-eviction totals). Caller decides whether to log.
    Best-effort throughout — never raises.
    """
    if policy.max_bytes == 0 and policy.max_files == 0:
        return {"name": policy.name, "removed_files": 0, "freed_bytes": 0,
                 "files_after": 0, "bytes_after": 0}
    lock = _lock_for(policy.name)
    if not lock.acquire(blocking=False):
        # Another thread is already enforcing this policy. Skipping is
        # safe — that thread will leave the cache within budget, and the
        # next write will trigger another check.
        return {"name": policy.name, "skipped": "in-progress"}
    try:
        try:
            files = sorted(
                ((p, p.stat().st_size, _file_age_key(p))
                  for p in policy.directory.glob(policy.glob)
                  if p.is_file()),
                key=lambda t: t[2],          # oldest first
            )
        except OSError as e:
            log.debug("cache enforce(%s): glob failed: %s", policy.name, e)
            return {"name": policy.name, "error": str(e)}
        total_bytes = sum(sz for _, sz, _ in files)
        total_files = len(files)
        removed = 0
        freed = 0
        i = 0
        while i < len(files) and (
            (policy.max_files and total_files - removed > policy.max_files) or
            (policy.max_bytes and total_bytes - freed > policy.max_bytes)
        ):
            p, sz, _ = files[i]
            try:
                p.unlink()
                removed += 1
                freed += sz
            except OSError as e:
                log.debug("cache enforce(%s): unlink %s failed: %s",
                           policy.name, p, e)
            i += 1
        result = {
            "name": policy.name,
            "removed_files": removed,
            "freed_bytes": freed,
            "files_after": total_files - removed,
            "bytes_after": total_bytes - freed,
        }
        if removed:
            log.info(
                "cache(%s) evicted %d file(s), freed %d bytes "
                "(now %d files / %d bytes)",
                policy.name, removed, freed,
                result["files_after"], result["bytes_after"],
            )
        return result
    finally:
        lock.release()


def policy_from_env(name: str, directory: Path, *,
                     default_bytes: int, default_files: int,
                     glob: str = "*") -> CachePolicy:
    """Build a policy with overrides from VME_CACHE_<NAME>_BYTES /
    VME_CACHE_<NAME>_FILES env vars. Useful for ops who want a tighter
    or looser cache budget without editing code."""
    max_bytes = env_int(
        f"VME_CACHE_{name.upper()}_BYTES",
        default_bytes,
        0,
        16 * 1024 * 1024 * 1024 * 1024,
    )
    max_files = env_int(
        f"VME_CACHE_{name.upper()}_FILES",
        default_files,
        0,
        10_000_000,
    )
    return CachePolicy(name=name, directory=directory,
                        max_bytes=max(0, max_bytes),
                        max_files=max(0, max_files),
                        glob=glob)
