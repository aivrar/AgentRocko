"""Best-effort page-cache warming; never a database validity decision.

The installed verifier calls this only after its package/update checks pass.
Resource startup runs its SQLite quick_check whenever the rollback journal is
hot (or when forced). On a clean shutdown it verifies the configuration hashes
instead, so a long synchronous whole-file read would only delay the boot: a
clean start asks the kernel to read ahead in the background and synchronously
warms just a small prefix holding the schema and the first table pages.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import time


MAX_PREFETCH_BYTES = 256 * 1024**2
PREFETCH_CHUNK_BYTES = 1024**2
# Pages this pass doesn't reach, the integrity scan reads cold at about 2 MB/s. A compact
# file reads at about 18 MB/s, so the deadline below is the real limit; the byte bound
# only has to sit above the file. The two memory bounds still apply.
PREFETCH_SECONDS = 15.0  # Cooperative between filesystem reads, not an I/O timeout.
MAX_CONFIGURATION_BYTES = 256 * 1024
# A clean start reads at most this prefix synchronously (about 0.25 s at the
# measured 18 MB/s portable-disk rate); the rest is a non-blocking kernel hint.
CLEAN_START_PREFETCH_BYTES = 4 * 1024**2
CLEAN_START_PREFETCH_SECONDS = 0.5
# SQLite's rollback-journal header; a zeroed header (PERSIST) is not hot.
JOURNAL_HEADER_BYTES = 28


def database_journal_is_clean(database: Path) -> bool:
    """Whether no rollback journal or WAL could require recovery on open.

    The journal is clean when it is absent, empty, or carries a full zeroed
    28-byte header (journal_mode=PERSIST finalisation); a shorter non-empty
    journal is a truncated stub and not clean. A non-empty WAL is never clean. Any
    doubt, including an unreadable or non-regular journal, reports not clean so
    callers fall back to the full startup check.
    """
    for suffix, header_matters in (('-journal', True), ('-wal', False)):
        sidecar = database.with_name(database.name + suffix)
        try:
            observed = sidecar.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if not stat.S_ISREG(observed.st_mode):
            return False
        if observed.st_size == 0:
            continue
        if not header_matters:
            return False
        try:
            with sidecar.open('rb') as stream:
                header = stream.read(JOURNAL_HEADER_BYTES)
        except OSError:
            return False
        if len(header) < JOURNAL_HEADER_BYTES or any(header):
            return False
    return True


def advise_database(database: Path, *, limit_bytes: int) -> bool:
    """Ask the kernel to read ahead without waiting; False where unsupported."""
    advise = getattr(os, 'posix_fadvise', None)
    willneed = getattr(os, 'POSIX_FADV_WILLNEED', None)
    if advise is None or willneed is None or limit_bytes <= 0:
        return False
    descriptor = None
    try:
        descriptor = os.open(database, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NONBLOCK', 0))
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or opened.st_size <= 0:
            return False
        advise(descriptor, 0, min(opened.st_size, limit_bytes), willneed)
        return True
    except OSError:
        return False
    finally:
        if descriptor is not None:
            os.close(descriptor)


def startup_prefetch_limit(ram_budget_bytes: object, available_bytes: object) -> int:
    if any(type(value) is not int or value <= 0 for value in (ram_budget_bytes, available_bytes)):
        return 0
    return min(MAX_PREFETCH_BYTES, ram_budget_bytes // 16, available_bytes // 16)


def _available_memory_bytes() -> int | None:
    try:
        with Path('/proc/meminfo').open('r', encoding='ascii') as stream:
            text = stream.read(32 * 1024 + 1)
        if len(text) > 32 * 1024:
            return None
        for line in text.splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[0] == 'MemAvailable:' and fields[1].isdigit() and fields[2] == 'kB':
                return int(fields[1]) * 1024
    except (OSError, UnicodeError, ValueError):
        pass
    return None


def prefetch_database(database: Path, *, ram_budget_bytes: object, available_bytes: object,
                      max_bytes: int | None = None, max_seconds: float | None = None) -> dict[str, object]:
    limit = startup_prefetch_limit(ram_budget_bytes, available_bytes)
    if max_bytes is not None:
        limit = min(limit, max(0, max_bytes))
    result: dict[str, object] = {'status': 'skipped', 'bytes_read': 0, 'limit_bytes': limit}
    if limit == 0:
        return result
    descriptor = None
    try:
        observed = database.lstat()
        if not stat.S_ISREG(observed.st_mode) or observed.st_size <= 0:
            return result
        descriptor = os.open(database, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NONBLOCK', 0))
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or opened.st_size <= 0 or (opened.st_dev, opened.st_ino, opened.st_size) != (observed.st_dev, observed.st_ino, observed.st_size):
            return result
        target_bytes = min(opened.st_size, limit)
        deadline = time.monotonic() + (PREFETCH_SECONDS if max_seconds is None else max_seconds)
        short_read = False
        while result['bytes_read'] < target_bytes and time.monotonic() < deadline:
            block = os.read(descriptor, min(PREFETCH_CHUNK_BYTES, target_bytes - result['bytes_read']))
            if not block:
                short_read = True
                break
            result['bytes_read'] += len(block)
        result['status'] = 'prefetched' if result['bytes_read'] == opened.st_size else 'partial'
        if result['status'] == 'partial':
            result['capped_by'] = ('size' if result['bytes_read'] == target_bytes else
                                   'short_read' if short_read else 'deadline')
    except (OSError, MemoryError):
        result['status'] = 'unavailable'
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return result


def prefetch_verified_startup_resources(state_root: Path = Path('/var/lib/agent-rocko')) -> dict[str, object]:
    """Warm only the fixed resource DB, without accepting or interpreting its data."""
    result: dict[str, object] = {'status': 'unavailable', 'bytes_read': 0, 'limit_bytes': 0}
    resource_root = state_root / 'resources'
    configuration = resource_root / 'config.json'
    try:
        if state_root.is_symlink() or resource_root.is_symlink():
            return result
        observed = configuration.lstat()
        if not stat.S_ISREG(observed.st_mode) or not 0 < observed.st_size <= MAX_CONFIGURATION_BYTES:
            return result
        descriptor = os.open(configuration, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NONBLOCK', 0))
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino, opened.st_size) != (observed.st_dev, observed.st_ino, observed.st_size):
                return result
            with os.fdopen(descriptor, 'rb') as stream:
                descriptor = None
                raw = stream.read(MAX_CONFIGURATION_BYTES + 1)
        finally:
            if descriptor is not None:
                os.close(descriptor)
        if len(raw) > MAX_CONFIGURATION_BYTES:
            return result
        from .global_resource_configuration import GlobalResourceConfiguration
        selected = GlobalResourceConfiguration.from_json(raw)
        database = resource_root / 'global.sqlite3'
        ram_budget = selected.budget.total.ram_bytes
        available = _available_memory_bytes()
        if not database_journal_is_clean(database):
            # A hot journal means startup runs the page-by-page quick_check.
            result = prefetch_database(database, ram_budget_bytes=ram_budget, available_bytes=available)
            result['journal'] = 'hot'
            return result
        advised = advise_database(database, limit_bytes=startup_prefetch_limit(ram_budget, available))
        result = prefetch_database(database, ram_budget_bytes=ram_budget, available_bytes=available,
                                   max_bytes=CLEAN_START_PREFETCH_BYTES,
                                   max_seconds=CLEAN_START_PREFETCH_SECONDS)
        result['journal'] = 'clean'
        result['advised'] = advised
        return result
    except (OSError, TypeError, ValueError, UnicodeError, MemoryError):
        return result
