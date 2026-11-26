"""Durable admission accounting for immutable harness blobs.

Space is reserved before publishing bytes. An interrupted publication therefore
overcounts rather than admitting unbounded data. Published evidence is never
automatically reclaimed: its references span several canonical authorities.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time

DEFAULT_ARTIFACT_STORE_BYTES = 2 * 1024**3
MAX_CHAT_ARTIFACT_BYTES = 8 * 1024**2
MAX_ARTIFACT_STORE_FILES = 100_000
_DIGEST = re.compile('[0-9a-f]{64}')
# Source277: the full check of an existing ledger runs in the background. Writes and status wait this long for it,
# then refuse; a busy ledger is retried after a short pause (another writer holds it, nothing is wrong).
LEDGER_VERIFY_WAIT_SECONDS = 30.0
LEDGER_LOCK_TIMEOUT_SECONDS = 5
LEDGER_BUSY_RETRY_SECONDS = 0.25
INCONSISTENT_LEDGER = 'artifact capacity accounting is inconsistent'
STORE_FULL = ('Harness evidence storage is full. Existing history is preserved; '
              'back up and review retained storage before creating new evidence.')


class HarnessArtifactCapacityError(ValueError):
    """New evidence cannot fit; retained evidence is still readable."""


class HarnessArtifactLedgerUnverified(ValueError):
    """The ledger's check after a start has not finished in time; nothing was reserved against unchecked totals."""


class _InconsistentLedger(ValueError):
    pass


class HarnessArtifactCapacity:
    def __init__(self, root: Path, *, max_bytes: int = DEFAULT_ARTIFACT_STORE_BYTES, inline=None):
        if type(max_bytes) is not int or not 1 <= max_bytes <= 16 * 1024**3:
            raise ValueError('artifact storage budget must be 1 byte to 16 GiB')
        self.root, self.max_bytes = root, max_bytes
        self.path = root / 'capacity.sqlite3'
        # Source279: the side table (harness_inline_artifacts) counts small rows; this ledger counts files only.
        # Every admission adds both, and the table's start check gates writes like this ledger's.
        self._inline = inline
        self._cache = None  # (ledger file key, file total): a row's admission reads the total without opening the ledger
        self._cache_lock = threading.Lock()
        # Source277: reading the whole ledger costs about 5 s cold at 4.4 MB on this disk, so an existing ledger is
        # checked in a background thread. reserve() and status() wait for it, bounded, and refuse on failure.
        self._verified = threading.Event()
        self._failure = None
        self._listeners = []
        self._listener_lock = threading.Lock()
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                if db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone():
                    raise ValueError('unrecognized artifact capacity database')
                db.execute('CREATE TABLE allocations (digest TEXT PRIMARY KEY, size INTEGER NOT NULL CHECK(size > 0))')
                db.execute('CREATE TABLE totals (singleton INTEGER PRIMARY KEY CHECK(singleton=1), bytes INTEGER NOT NULL, files INTEGER NOT NULL)')
                total = count = 0
                # One-time adoption of legacy blobs. Verify bytes on normal reads;
                # never hash all retained evidence just to report disk pressure.
                for digest, size in self._legacy_inventory():
                    count += 1
                    if count > MAX_ARTIFACT_STORE_FILES:
                        raise HarnessArtifactCapacityError('legacy artifact inventory exceeds 100,000 files; offline storage review required')
                    db.execute('INSERT INTO allocations VALUES (?,?)', (digest, size))
                    total += size
                db.execute('INSERT INTO totals VALUES (1,?,?)', (total, count))
                db.execute('PRAGMA user_version=1')
            elif version != 1:
                raise ValueError('unsupported artifact capacity version')
            if version == 0:
                # A ledger created or adopted just now is checked before first use, as before.
                self._check(db)
            db.commit()
        if version == 0:
            self._verified.set()
        else:
            threading.Thread(target=self._verify, name='artifact-ledger-verify', daemon=True).start()

    @staticmethod
    def _check(db):
        total, count = db.execute('SELECT bytes,files FROM totals WHERE singleton=1').fetchone()
        actual = db.execute('SELECT COALESCE(SUM(size),0),COUNT(*) FROM allocations').fetchone()
        # Source277: only a mismatch or a negative total is inconsistent. Totals over a cap are a full store:
        # reserve() refuses it as HarnessArtifactCapacityError and status() reports it exhausted.
        if tuple(actual) != (total, count) or min(total, count) < 0:
            raise _InconsistentLedger(INCONSISTENT_LEDGER)

    def _verify(self):
        failure = 'artifact capacity ledger check stopped before finishing'
        try:
            while True:
                try:
                    with self._connection() as db:
                        # A deferred read: a shared lock and one consistent snapshot, never a writer's lock.
                        db.execute('BEGIN')
                        try:
                            self._check(db)
                        finally:
                            db.rollback()
                    failure = None
                    break
                except sqlite3.OperationalError as error:
                    # Busy or locked: another connection holds the ledger. Retry; it says nothing about consistency.
                    if (getattr(error, 'sqlite_errorcode', None) or 0) & 0xFF not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                time.sleep(LEDGER_BUSY_RETRY_SECONDS)
        except _InconsistentLedger:
            failure = INCONSISTENT_LEDGER
        except Exception as error:  # noqa: BLE001 - recorded; every later reserve() refuses with it
            failure = f'artifact capacity ledger could not be verified ({type(error).__name__})'
        finally:
            with self._listener_lock:
                self._failure = failure
                self._verified.set()
                listeners, self._listeners = (self._listeners if failure is not None else []), []
            for listener in listeners:
                try:
                    listener(failure)
                except Exception:  # noqa: BLE001 - a report only; writes already refuse with the recorded failure
                    pass

    @property
    def verification_pending(self) -> bool:
        return not self._verified.is_set() or (self._inline is not None and self._inline.verification_pending)

    def on_verification_failed(self, listener) -> None:
        """Call listener(reason) once per failed check (this ledger's, the side table's): from the check's thread, or
        now if it already failed."""
        if not callable(listener):
            raise TypeError('listener must be callable')
        if self._inline is not None:
            self._inline.on_verification_failed(listener)
        with self._listener_lock:
            if not self._verified.is_set():
                self._listeners.append(listener)
                return
            failure = self._failure
        if failure is not None:
            listener(failure)

    def _checked(self):
        if not self._verified.wait(LEDGER_VERIFY_WAIT_SECONDS):
            raise HarnessArtifactLedgerUnverified(
                'The evidence ledger is still being checked after a start; nothing was written. Try again shortly.')
        if self._failure is None and self._inline is not None:
            return self._inline.checked()
        return self._failure

    def _ledger_key(self):
        """Changes on every ledger commit: size, mtime and SQLite's file change counter (header bytes 24-27, kept
        current in rollback journal modes such as PERSIST). The counter covers two commits within one mtime tick."""
        with self.path.open('rb') as stream:
            info = os.fstat(stream.fileno())
            stream.seek(24)
            counter = stream.read(4)
        return info.st_size, info.st_mtime_ns, counter

    def reserved_bytes(self) -> int:
        """The ledger's file total, waiting for and honouring the start checks. Held in memory and re-read only when
        the ledger file changed, so admitting a small row never opens the ledger (auditor 279 change 1)."""
        failure = self._checked()
        if failure is not None:
            raise ValueError(failure)
        key = self._ledger_key()
        with self._cache_lock:
            if self._cache is not None and self._cache[0] == key:
                return self._cache[1]
        with self._connection() as db:
            total = db.execute('SELECT bytes FROM totals WHERE singleton=1').fetchone()[0]
        with self._cache_lock:
            # The key from before the read: a commit in between only costs one more read later.
            self._cache = (key, total)
        return total

    @contextmanager
    def _connection(self):
        if self.path.is_symlink() or (self.path.exists() and not stat.S_ISREG(self.path.lstat().st_mode)):
            raise ValueError('artifact capacity database must be a regular file')
        db = sqlite3.connect(self.path, timeout=LEDGER_LOCK_TIMEOUT_SECONDS, isolation_level=None)
        try:
            if os.name != 'nt':
                os.chmod(self.path, 0o600)
            db.execute('PRAGMA synchronous=FULL')
            if db.execute('PRAGMA page_size').fetchone()[0] != 4096:
                raise ValueError('unsupported artifact capacity page size')
            db.execute('PRAGMA journal_mode=PERSIST')
            db.execute('PRAGMA journal_size_limit=1048576')
            # Bound metadata independently of blob bytes (4 KiB SQLite pages).
            db.execute('PRAGMA max_page_count=8192')
            yield db
        finally:
            db.close()

    def _legacy_inventory(self):
        with os.scandir(self.root / 'blobs' / 'sha256') as prefixes:
            for prefix in prefixes:
                if not re.fullmatch('[0-9a-f]{2}', prefix.name) or not prefix.is_dir(follow_symlinks=False):
                    raise ValueError('artifact prefix must be a managed directory')
                with os.scandir(prefix.path) as blobs:
                    for blob in blobs:
                        # Unknown legacy files require offline review; never
                        # guess that an interrupted write is unused evidence.
                        if not blob.is_file(follow_symlinks=False):
                            raise ValueError('artifact blob must be a regular file')
                        if not _DIGEST.fullmatch(blob.name) or not blob.name.startswith(prefix.name):
                            raise ValueError('unrecognized artifact file; offline storage review required')
                        size = blob.stat(follow_symlinks=False).st_size
                        if not 1 <= size <= MAX_CHAT_ARTIFACT_BYTES:
                            raise ValueError('legacy artifact size failed integrity verification')
                        yield blob.name, size

    def reserve(self, digest: str, size: int, *, large_chat=False) -> None:
        maximum = MAX_CHAT_ARTIFACT_BYTES if large_chat else 2 * 1024**2
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest) or type(size) is not int or not 1 <= size <= maximum:
            raise ValueError('invalid artifact space reservation')
        failure = self._checked()
        if failure is not None:
            raise ValueError(failure)
        # Source279: rows count toward the same budget. Read just before this ledger's lock; overshoot bound: rows
        # committed since then, at most one in-flight row (12 KiB or less) per concurrent row writer. Never unbounded.
        inline_bytes = self._inline.usage()[0] if self._inline is not None else 0
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT size FROM allocations WHERE digest=?', (digest,)).fetchone()
            if prior:
                if prior[0] != size:
                    raise ValueError('artifact reservation size changed')
                return
            total, count = db.execute('SELECT bytes,files FROM totals WHERE singleton=1').fetchone()
            if total + inline_bytes + size > self.max_bytes or count >= MAX_ARTIFACT_STORE_FILES:
                raise HarnessArtifactCapacityError(STORE_FULL)
            db.execute('INSERT INTO allocations VALUES (?,?)', (digest, size))
            db.execute('UPDATE totals SET bytes=bytes+?,files=files+1 WHERE singleton=1', (size,))
            db.commit()
        with self._cache_lock:
            # This process's own commit keeps the held total current. A commit by another process in the moment
            # between this commit and the key read is missed until the next change: one file, inside the bound.
            self._cache = (self._ledger_key(), total + size)

    def status(self) -> dict:
        failure = self._checked()
        with self._connection() as db:
            total, count = db.execute('SELECT bytes,files FROM totals WHERE singleton=1').fetchone()
        inline_bytes = inline_rows = 0
        if self._inline is not None:
            try:
                inline_bytes, inline_rows = self._inline.usage()
            except sqlite3.DatabaseError:
                if failure is None:
                    raise
                inline_bytes = inline_rows = None  # unreadable and already reported failed: shown as unknown, not 0
        fraction = max((total + (inline_bytes or 0)) / self.max_bytes, count / MAX_ARTIFACT_STORE_FILES)
        # Source277: a failed check stops new writes, so it reads as exhausted, and ledger says why.
        pressure = ('exhausted' if failure is not None or fraction >= 1
                    else 'warning' if fraction >= .8 else 'normal')
        return dict(reserved_bytes=total + (inline_bytes or 0), max_bytes=self.max_bytes, reserved_files=count,
                    inline_bytes=inline_bytes, inline_rows=inline_rows,
                    max_files=MAX_ARTIFACT_STORE_FILES, pressure=pressure,
                    automatic_deletion=False, accounting='conservative_reservations',
                    metadata_max_bytes=32 * 1024**2, journal_max_bytes=1024**2,
                    ledger='failed' if failure is not None else 'verified')
