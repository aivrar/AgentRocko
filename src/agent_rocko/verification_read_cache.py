"""Bounded, request-local cache retention for sequential integrity reads.

This is an I/O optimization, never resource admission. A successful existing
headroom check can budget retained pages after the requested RAM reservation.
Unknown or scarce headroom keeps the consumed-range retirement behavior.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import os
import stat
import mmap
import threading
import time
from pathlib import Path, PurePosixPath

from .log_failure_note import note_failure


READ_CACHE_CHUNK_BYTES = 8 * 1024 * 1024
RETENTION_SAMPLE_SECONDS = 3.0
# At most one scope may spend the observed spare headroom in this process.
# Other verification runs still hash concurrently and retire consumed ranges.
_retention_lock = threading.Lock()


@dataclass(frozen=True)
class _ReadCacheBudget:
    reserved_bytes: int
    remaining_bytes: int | None = None
    observed_at: float | None = None
    retained_bytes: int = 0
    retired_bytes: int = 0
    refresh_headroom: object = None


class _ReadCacheScope:
    """Thread-safe shared holder so parallel hash workers share one request budget."""

    __slots__ = ("lock", "state")

    def __init__(self, state: _ReadCacheBudget):
        self.lock = threading.Lock()
        self.state = state


_budget: ContextVar[_ReadCacheScope | None] = ContextVar("verification_read_cache_budget", default=None)


@contextmanager
def verification_cache_scope(reserved_bytes: int, *, refresh_headroom=None):
    """One resolution; concurrent hashing never waits for retention ownership."""
    if type(reserved_bytes) is not int or reserved_bytes < 0:
        raise ValueError("verification RAM reservation must be non-negative")
    if refresh_headroom is not None and not callable(refresh_headroom):
        raise TypeError("verification headroom refresher must be callable")
    scope = _ReadCacheScope(_ReadCacheBudget(reserved_bytes, refresh_headroom=refresh_headroom))
    token = _budget.set(scope)
    try:
        yield
    finally:
        with scope.lock:
            observed = scope.state.observed_at
        if observed is not None:
            _retention_lock.release()
        _budget.reset(token)


def record_verification_headroom(headroom_bytes: int, reserved_bytes: int, *, observed_at: float | None = None) -> None:
    """Reuse only the first successful matching admission observation, no I/O."""
    scope = _budget.get()
    if scope is None:
        return
    with scope.lock:
        current = scope.state
        if (current.remaining_bytes is not None
                or current.reserved_bytes != reserved_bytes
                or type(headroom_bytes) is not int or type(reserved_bytes) is not int
                or reserved_bytes < 0 or headroom_bytes < reserved_bytes):
            return
        if not _retention_lock.acquire(blocking=False):
            scope.state = replace(current, remaining_bytes=0)
            return
        scope.state = replace(current, remaining_bytes=headroom_bytes-reserved_bytes,
                              observed_at=time.monotonic() if observed_at is None else observed_at)


def retire_verified_file_cache(size_bytes: int) -> bool:
    """Choose once per file; even small package files spend page-cache space."""
    scope = _budget.get()
    if scope is None:
        return size_bytes >= READ_CACHE_CHUNK_BYTES
    with scope.lock:
        current = _refresh_if_stale_locked(scope)
        # Thousands of small files and their partial final pages are material.
        # Charge resident pages, not only large files or their logical byte length.
        charge = ((size_bytes + mmap.PAGESIZE - 1) // mmap.PAGESIZE) * mmap.PAGESIZE
        if (_retention_fresh(current) and current.remaining_bytes is not None
                and charge <= current.remaining_bytes):
            scope.state = replace(current, remaining_bytes=current.remaining_bytes-charge,
                                  retained_bytes=current.retained_bytes+charge)
            return False
        scope.state = replace(current, retired_bytes=current.retired_bytes+charge)
        return True


def _retention_fresh(current):
    return (current is not None and current.observed_at is not None
            and 0 <= time.monotonic() - current.observed_at <= RETENTION_SAMPLE_SECONDS)


def _refresh_if_stale_locked(scope: _ReadCacheScope) -> _ReadCacheBudget:
    # Only the scope already holding retention ownership may refresh. Unknown
    # initial headroom, nested scopes and competing readers cannot borrow it.
    current = scope.state
    if (current.observed_at is None or _retention_fresh(current)
            or current.refresh_headroom is None):
        return current
    try:
        headroom, observed_at = current.refresh_headroom(current.reserved_bytes)
        if (type(headroom) is not int or headroom < current.reserved_bytes
                or type(observed_at) not in (int, float)
                or not 0 <= time.monotonic()-observed_at <= RETENTION_SAMPLE_SECONDS):
            raise ValueError("verification headroom is unavailable or stale")
        # Retention is reclaimable cache, not a new allocation or permission.
        # Renew freshness, never replenish the initial finite spending budget.
        current = replace(current, observed_at=observed_at,
            remaining_bytes=min(current.remaining_bytes, headroom-current.reserved_bytes))
    except Exception:
        # Stop refreshing after the first refusal; readers retire consumed pages
        # normally. Optional cache hints must not fail integrity verification.
        current = replace(current, remaining_bytes=0, refresh_headroom=None)
    scope.state = current
    return current


def expire_retained_file_cache(size_bytes: int) -> bool:
    """A long hash cannot keep relying on its initial healthy observation.

    Call only for a previously retained file, until this first returns true.
    Its already-consumed prefix will then also receive retirement advice.
    """
    scope = _budget.get()
    if scope is None:
        return False
    with scope.lock:
        current = _refresh_if_stale_locked(scope)
        if _retention_fresh(current):
            return False
        charge = ((size_bytes + mmap.PAGESIZE - 1) // mmap.PAGESIZE) * mmap.PAGESIZE
        scope.state = replace(current, retained_bytes=max(0, current.retained_bytes-charge),
                              retired_bytes=current.retired_bytes+charge)
        return True


def verification_cache_observation() -> dict[str, int | str | None]:
    scope = _budget.get()
    if scope is None:
        return {"policy": "retire_unknown_headroom"}
    with scope.lock:
        current = scope.state
    return {"policy": ("bounded_retention" if _retention_fresh(current) else "retire_stale_headroom") if current.observed_at is not None else "retire_unknown_headroom",
            "reserved_bytes": current.reserved_bytes, "remaining_bytes": current.remaining_bytes,
            "retained_bytes": current.retained_bytes, "retired_bytes": current.retired_bytes}


def release_consumed_read_cache(descriptor: int, offset: int, length: int) -> bool:
    """Retire only already-consumed ranges on the caller's open regular file.

    This does not delete data, unmap model memory, flush dirty pages, or promise
    immediate host reclamation. Unsupported kernels/filesystems keep the cache;
    the caller still hashes every byte and performs all file-identity checks.
    """
    advise = getattr(os, "posix_fadvise", None)
    advice = getattr(os, "POSIX_FADV_DONTNEED", None)
    if advise is None or advice is None or length <= 0:
        return False
    try:
        advise(descriptor, offset, length, advice)
        return True
    except OSError as error:
        note_failure("verification.cache_release_failed",
                     "The page-cache release hint for a read file range failed, so that range stays cached.",
                     component="verification_read_cache", error=error, code="verification.cache_release_failed",
                     kind="resource")
        return False


def retire_released_file_cache(path) -> int:
    """Advise clean pages only; never read, hash, write or delete weights."""
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
                             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(descriptor)
        if stat.S_ISREG(info.st_mode) and release_consumed_read_cache(descriptor, 0, info.st_size):
            return info.st_size
    except OSError as error:
        note_failure("verification.cache_retire_failed",
                     "The page-cache release for a released model file could not be started, so that file stays "
                     "cached.",
                     component="verification_read_cache", error=error, code="verification.cache_retire_failed",
                     kind="resource")
        pass
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
    return 0


def retire_released_runtime_cache(runtime, *, deadline: float, advised: set) -> dict:
    """Hint only large files listed in the released managed runtime's manifest.

    The assembly was verified before launch. This is best-effort retirement,
    not a new integrity decision, tree verification, or permission to mutate.
    """
    result = {"cache_runtime_advised_bytes": 0, "cache_runtime_advised_files": 0,
              "cache_runtime_errors": 0}
    try:
        if time.monotonic() >= deadline:
            return result
        if runtime is None or runtime.native_component_root is None:
            return result
        target = Path(runtime.native_component_root) / "components" / runtime.component_id
        if target.is_symlink() or target.resolve(strict=True) != runtime.working_directory:
            return result
        root = target / "runtime"
        manifest = root / "runtime-manifest.json"
        if root.is_symlink() or manifest.is_symlink() or not manifest.is_file():
            return result
        from .bounded_json import read_bounded_json
        from .isolated_python_runtime import MAX_MANIFEST_BYTES
        body = read_bounded_json(manifest, max_bytes=MAX_MANIFEST_BYTES)
        rows = body["tree"]["files"]
        if not isinstance(rows, list):
            raise ValueError("invalid runtime cache file list")
        root = root.resolve(strict=True)
        selected = 0
        for row in rows:
            if time.monotonic() >= deadline:
                break
            if not isinstance(row, dict) or type(row.get("bytes")) is not int or row["bytes"] < READ_CACHE_CHUNK_BYTES:
                continue
            selected += 1
            if selected > 4096:
                break
            try:
                relative = PurePosixPath(row["path"])
                if relative.is_absolute() or ".." in relative.parts or str(relative) != row["path"] or "\\" in row["path"]:
                    raise ValueError("runtime cache path is not relative")
                path = (root / relative).resolve(strict=True)
                if not path.is_relative_to(root) or path.stat().st_size != row["bytes"]:
                    raise ValueError("runtime cache file moved or changed")
                if path in advised:
                    continue
                advised.add(path)
                size = retire_released_file_cache(path)
                result["cache_runtime_advised_files"] += int(size > 0)
                result["cache_runtime_advised_bytes"] += size
                result["cache_runtime_errors"] += int(size == 0)
            except (OSError, ValueError, TypeError, KeyError) as error:
                note_failure("verification.runtime_cache_file_skipped",
                             "The page-cache release for one file of a released runtime was skipped.",
                             component="verification_read_cache", error=error,
                             code="verification.runtime_cache_file_skipped")
                result["cache_runtime_errors"] += 1
    except Exception as note_error:
        note_failure("verification.runtime_cache_skipped",
                     "The page-cache release for a released runtime was skipped.",
                     component="verification_read_cache", error=note_error,
                     code="verification.runtime_cache_skipped")
        result["cache_runtime_errors"] += 1
    return result
