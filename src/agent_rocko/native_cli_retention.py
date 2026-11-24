"""Small idle-only batches for redundant AR-owned Grok transcripts and logs.

AR's canonical conversation, authentication and configuration are never pruned.
Shared profile leases cover normal, gateway and custom-executable model calls.
"""
from contextlib import contextmanager
from collections import OrderedDict, deque
from itertools import islice
import os
from pathlib import Path
import re
import stat
import time
import threading

from .bounded_json import read_bounded_json
from .native_cli_runtime import write_document

SESSION_AGE_NS = 24 * 60 * 60 * 1_000_000_000
INTERVAL_NS = 60 * 1_000_000_000
LOG_LIMIT_BYTES = 8 * 1024 * 1024
LOG_TAIL_BYTES = 512 * 1024
_SESSION = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z')
_SCANS = OrderedDict()
_SCANS_LOCK = threading.Lock()
_SCAN_STEPS = 256


def _directory(path):
    # Check every ancestor before opening a lock or deleting anything.
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise ValueError('CLI maintenance requires real directories')


@contextmanager
def _lock(path, *, shared=False):
    import fcntl
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(descriptor).st_nlink != 1:
            raise ValueError('CLI lock must not be hard-linked')
        fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


LOGIN_LOCK_NAME = '.ar-login.lock'
LOGIN_WAIT_POLL_SECONDS = 0.25


@contextmanager
def cli_login_use(home, *, exclusive, cancelled=None, wait=True):
    """Source292: one CLI login, across processes. A CLI job on a copied login (Grok) holds it exclusive for the whole
    job, so the login's rotating refresh token has one writer; the app's own calls on that login hold it shared.
    Either waits, polling, for the other; a cancelled wait ends with ModelExecutionCancelled. `wait=False` raises
    BlockingIOError at once instead (background housekeeping, retried later)."""
    if os.name != 'posix' or not home:
        yield
        return
    import fcntl
    import time
    from .model_provider import ModelExecutionCancelled
    root = Path(home).absolute()
    _directory(root)
    descriptor = os.open(root / LOGIN_LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(descriptor).st_nlink != 1:
            raise ValueError('CLI lock must not be hard-linked')
        while True:
            try:
                fcntl.flock(descriptor, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    raise
                if cancelled is not None and cancelled.is_set():
                    raise ModelExecutionCancelled() from None
                time.sleep(LOGIN_WAIT_POLL_SECONDS)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def grok_profile_use(home):
    """No queuing behind cleanup. A busy short batch defers the model start."""
    if os.name != 'posix' or not home:
        yield
        return
    root = Path(home).absolute()
    _directory(root)
    with _lock(root / '.ar-execution.lock', shared=True):
        yield


def _children(root):
    # Path.iterdir materializes a directory in some supported Python versions.
    # Keep the OS iterator open only for this bounded, resumable inventory walk.
    with os.scandir(root) as entries:
        for entry in entries:
            yield Path(entry.path)


def _session_rows(root):
    """Stream progress, including non-session entries, without a global cap."""
    if not root.exists():
        return
    _directory(root)
    for workspace in _children(root):
        yield None  # Empty or unrelated directories still consume scan budget.
        if workspace.is_symlink() or not workspace.is_dir():
            continue
        try:
            for entry in _children(workspace):
                yield (workspace.name + '/' + entry.name, entry) if _SESSION.fullmatch(entry.name) else None
        except FileNotFoundError:
            continue


def _scan_page(root, size, deadline):
    """Retain at most one OS cursor and one small pending batch per profile.

    Cursors are process-local; a restart safely begins a new walk. Successfully
    removed old entries disappear, and unchanged young entries are revisited
    on the next walk. No new persistent inventory or transcript database.
    """
    key = str(root)
    identity = None if not root.exists() else (root.stat().st_dev, root.stat().st_ino)
    with _SCANS_LOCK:
        scan = _SCANS.pop(key, None)
        if scan is not None and scan['identity'] != identity:
            scan['iterator'].close()
            scan = None
        if scan is None:
            scan = {'identity': identity, 'iterator': _session_rows(root), 'pending': deque(), 'done': False}
        _SCANS[key] = scan
        while len(_SCANS) > 32:
            _, previous = _SCANS.popitem(last=False)
            try:
                previous['iterator'].close()
            except ValueError:
                pass  # Another trusted root may be scanning on another thread.
    if scan['done'] and not scan['pending']:
        scan['iterator'] = _session_rows(root)
        scan['done'] = False
    steps = 0
    while len(scan['pending']) < size and steps < _SCAN_STEPS and time.monotonic() < deadline:
        try:
            row = next(scan['iterator'])
        except StopIteration:
            scan['done'] = True
            break
        steps += 1
        if row is not None:
            scan['pending'].append(row)
    return scan, steps


def _remove_old_session(path, cutoff):
    """Preflight a flat UUID session; refuse links, nested trees and recent files."""
    _directory(path)
    entries = list(islice(_children(path), 65))
    if len(entries) > 64:
        return 0, False
    infos = [entry.lstat() for entry in entries]
    if path.stat().st_mtime_ns > cutoff or any(
        not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mtime_ns > cutoff
        for info in infos
    ):
        return 0, False
    with_directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for entry, info in zip(entries, infos):
            current = os.stat(entry.name, dir_fd=with_directory, follow_symlinks=False)
            if (current.st_ino, current.st_dev, current.st_mtime_ns, current.st_nlink) != (
                info.st_ino, info.st_dev, info.st_mtime_ns, 1
            ):
                return 0, False
        for entry in entries:
            os.unlink(entry.name, dir_fd=with_directory)
    finally:
        os.close(with_directory)
    path.rmdir()
    return sum(info.st_size for info in infos), True


def _trim_log(path):
    if not path.exists():
        return 0
    _directory(path.parent)
    descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size <= LOG_LIMIT_BYTES:
            return 0
        os.lseek(descriptor, -LOG_TAIL_BYTES, os.SEEK_END)
        tail = os.read(descriptor, LOG_TAIL_BYTES)
        # Keep complete recent records rather than an invalid first fragment.
        split = tail.find(b'\n')
        tail = tail[split + 1:] if split >= 0 else b''
        os.lseek(descriptor, 0, os.SEEK_SET)
        remaining = memoryview(tail)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError('CLI diagnostic trim made no write progress')
            remaining = remaining[written:]
        os.ftruncate(descriptor, len(tail))
        return info.st_size - len(tail)
    finally:
        os.close(descriptor)


def maintain_grok_profiles(state_root, *, force=False, batch_size=32, now_ns=None):
    """Nonblocking, throttled sweep. A cursor makes bounded batches progress.

    Young sessions are protected even if they exceed a size target. This is a
    retention policy, not a promise of a hard total disk quota.
    """
    if os.name != 'posix':
        return {'status': 'unsupported', 'reclaimed_bytes': 0}
    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise ValueError('CLI cleanup batch must be between 1 and 256')
    root = Path(state_root).absolute() / 'harness/native-cli'
    _directory(root)
    now = time.time_ns() if now_ns is None else now_ns
    report = {'status': 'completed', 'reclaimed_bytes': 0, 'removed_sessions': 0,
              'examined_sessions': 0, 'scanned_entries': 0, 'busy_profiles': 0}
    try:
        with _lock(root / '.maintenance.lock'):
            marker = root / '.retention.json'
            prior = read_bounded_json(marker, max_bytes=4096) if marker.exists() else {}
            if not isinstance(prior, dict) or type(prior.get('at_ns', 0)) is not int:
                raise ValueError('CLI retention cursor is invalid')
            if not force and 0 <= now - prior.get('at_ns', 0) < INTERVAL_NS:
                return {**report, 'status': 'throttled'}
            cursors = dict(prior.get('cursors', {}))
            deadline = time.monotonic() + 2
            for role in ('worker', 'reviewer'):
                home = root / role / 'home/.grok'
                if not home.exists():
                    continue
                _directory(home)
                # Enumeration runs outside the inference-blocking profile lock.
                scan, steps = _scan_page(home / 'sessions', batch_size, deadline)
                report['scanned_entries'] += steps
                if time.monotonic() >= deadline:
                    break
                try:
                    with _lock(home / '.ar-execution.lock'):
                        for filename in ('agent-rocko.jsonl', 'unified.jsonl'):
                            if time.monotonic() >= deadline:
                                break
                            report['reclaimed_bytes'] += _trim_log(home / 'logs' / filename)
                        for workspace in {path.parent for _, path in scan['pending']}:
                            if time.monotonic() > deadline:
                                break
                            report['reclaimed_bytes'] += _trim_log(workspace / 'prompt_history.jsonl')
                        for _ in range(min(batch_size, len(scan['pending']))):
                            if time.monotonic() > deadline:
                                break
                            key, path = scan['pending'].popleft()
                            cursors[role] = key
                            report['examined_sessions'] += 1
                            if path.is_symlink() or not path.is_dir():
                                continue
                            try:
                                reclaimed, removed = _remove_old_session(path, now - SESSION_AGE_NS)
                            except FileNotFoundError:
                                continue
                            report['reclaimed_bytes'] += reclaimed
                            report['removed_sessions'] += int(removed)
                        if scan['done'] and not scan['pending']:
                            cursors[role] = ''
                except BlockingIOError:
                    report['busy_profiles'] += 1
            write_document(marker, {'at_ns': now, 'cursors': cursors})
    except BlockingIOError:
        report['status'] = 'busy'
    return report
