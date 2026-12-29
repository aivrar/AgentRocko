"""Source279: small harness evidence in one side database next to the blob files.

Content of at most INLINE_LIMIT_BYTES is written as one row and its totals in one WAL commit, instead of a ledger
reservation plus a file, a prefix directory and two fsyncs. Each database counts only what it holds: the capacity
ledger counts files, this table counts rows, and every admission check adds both (see HarnessArtifactCapacity).

inline.sqlite3 with its -wal and -shm is one unit. Copy the artifact root only while Agent Rocko is stopped.
"""
from __future__ import annotations

from contextlib import closing
import errno
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import time
import weakref

try:
    import resource
except ImportError:  # Windows has no per-process file size limit
    resource = None

from .harness_event_store import WAL_SIZE_LIMIT_BYTES, _try_lock_descriptor, _wal_checkpoint_pages

INLINE_DATABASE = "inline.sqlite3"
INLINE_LIMIT_BYTES = 12 * 1024  # the schema's own bound; the store chooses rows at or below its INLINE_MAX_BYTES
INLINE_CHECK_THREAD = "artifact-inline-verify"
INCONSISTENT_INLINE = "inline evidence accounting is inconsistent"
_LOCK_TIMEOUT_SECONDS = 5  # busy wait for the writer and readers, as the ledger has
_FRAME_HEADER_BYTES, _WAL_HEADER_BYTES = 24, 32
AUDIT_QUERY = "SELECT COALESCE(SUM(size),0),COUNT(*) FROM inline_blobs INDEXED BY inline_size"
_SCHEMA = (
    # A rowid table: the size index then holds (size, rowid) only, not a copy of every digest. created_ns gives each
    # row an age for retention (files have mtime). data is last, so reading size never touches the content.
    "CREATE TABLE inline_blobs (id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE, "
    f"size INTEGER NOT NULL CHECK(size BETWEEN 1 AND {INLINE_LIMIT_BYTES}), "
    "created_ns INTEGER NOT NULL CHECK(created_ns > 0), data BLOB NOT NULL)",
    "CREATE INDEX inline_size ON inline_blobs(size)",  # the start check's SUM/COUNT reads this index, not every row
    "CREATE TABLE inline_totals (singleton INTEGER PRIMARY KEY CHECK(singleton=1), bytes INTEGER NOT NULL, "
    "rows INTEGER NOT NULL)",
    "INSERT INTO inline_totals VALUES (1,0,0)",
)


class HarnessArtifactChangedWhileReading(ValueError):
    """The side database changed during a read-only read; retry. It is not evidence corruption."""


class _InconsistentInline(ValueError):
    pass


def _close_sqlite_quietly(db: sqlite3.Connection) -> None:
    try:
        if db.in_transaction:
            db.execute("ROLLBACK")
    except sqlite3.Error:
        pass
    try:
        db.close()
    except sqlite3.Error:
        pass


class _ThreadReaderHandle:
    """Owns one thread-local read-only SQLite connection and closes it on thread exit."""

    def __init__(self, table: "InlineArtifactTable", tid: int, db: sqlite3.Connection) -> None:
        self._table_ref = weakref.ref(table)
        self._tid = tid
        self.db: sqlite3.Connection | None = db

    def close(self) -> None:
        db = self.db
        if db is None:
            return
        self.db = None
        table = self._table_ref()
        if table is not None:
            table._detach_reader(self._tid, db)
        _close_sqlite_quietly(db)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def _file_size_limit() -> int | None:
    """This process's per-file size limit (the self-build box allows 1 MiB), or None when there is none."""
    if resource is None:
        return None
    limit = resource.getrlimit(resource.RLIMIT_FSIZE)[0]
    return None if limit == resource.RLIM_INFINITY else limit


class InlineArtifactTable:
    """inline.sqlite3: reads for any store, writes and the start check for a writable one."""

    def __init__(self, root: Path, *, read_only: bool) -> None:
        self.root, self.read_only = root, read_only
        self.path = root / INLINE_DATABASE
        self._readers = threading.local()  # one mode=ro connection per live thread, closed on thread exit
        self._reader_lock = threading.RLock()
        self._reader_dbs: dict[int, sqlite3.Connection] = {}
        self._write_lock = threading.Lock()
        self._writer_db = None
        self._verified = threading.Event()
        self._failure = None
        self._listeners = []
        self._listener_lock = threading.Lock()
        if read_only or self._existing() is None:
            self._verified.set()  # nothing to check: a new table starts consistent
        else:
            threading.Thread(target=self._verify, name=INLINE_CHECK_THREAD, daemon=True).start()

    # ---- reads (unchanged from Source278) ----

    def _existing(self) -> Path | None:
        if not self.path.exists() and not self.path.is_symlink():
            return None  # absent: no SQL, and nothing is created
        if self.path.is_symlink() or not stat.S_ISREG(self.path.lstat().st_mode):
            raise ValueError("inline artifact database must be a regular file")
        return self.path

    def _detach_reader(self, tid: int, db: sqlite3.Connection) -> None:
        with self._reader_lock:
            if self._reader_dbs.get(tid) is db:
                self._reader_dbs.pop(tid, None)

    def _prune_dead_readers(self) -> None:
        if not self._reader_dbs:
            return
        live_ids = {t.ident for t in threading.enumerate() if t.ident is not None}
        stale: list[sqlite3.Connection] = []
        with self._reader_lock:
            for tid in list(self._reader_dbs):
                if tid not in live_ids:
                    stale.append(self._reader_dbs.pop(tid))
        for db in stale:
            _close_sqlite_quietly(db)

    def _query(self, query):
        """Run query(db) against the side database; None when it does not exist."""
        path = self._existing()
        if path is None:
            return None
        if not self.read_only:
            handle = getattr(self._readers, "handle", None)
            db = handle.db if handle is not None else None
            if db is None:
                self._prune_dead_readers()
                tid = threading.get_ident()
                db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None,
                                     timeout=_LOCK_TIMEOUT_SECONDS, check_same_thread=False)
                previous = None
                with self._reader_lock:
                    previous = self._reader_dbs.get(tid)
                    self._reader_dbs[tid] = db
                if previous is not None and previous is not db:
                    _close_sqlite_quietly(previous)
                self._readers.handle = _ThreadReaderHandle(self, tid, db)
            # One snapshot per read, always ended: an idle pool thread never holds a read transaction that would
            # stop checkpoints and let the WAL outgrow its limits.
            db.execute("BEGIN")
            try:
                return query(db)
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")
        # A read-only store (the archive CLI) creates nothing: immutable while no -wal exists, else mode=ro. Either way
        # the files are compared before and after, so a writer arriving mid-read is a retry, not corruption.
        wal = Path(f"{path}-wal")

        def state():
            info = path.stat()
            return info.st_size, info.st_mtime_ns, wal.exists() and wal.stat().st_size, wal.exists()
        before = state()
        immutable = "" if before[3] else "&immutable=1"
        db = sqlite3.connect(f"{path.as_uri()}?mode=ro{immutable}", uri=True)
        try:
            result = query(db)
        except sqlite3.DatabaseError:
            if state() != before:
                raise HarnessArtifactChangedWhileReading("evidence storage changed while reading; retry") from None
            raise
        finally:
            db.close()
        if state() != before:
            raise HarnessArtifactChangedWhileReading("evidence storage changed while reading; retry")
        return result

    def size(self, digest: str) -> int | None:
        row = self._query(lambda db: db.execute("SELECT size FROM inline_blobs WHERE digest=?", (digest,)).fetchone())
        return None if row is None else row[0]

    def read(self, digest: str, size_bytes: int) -> bytes | None:
        def query(db):
            # The stored size is read and checked before the data is fetched.
            row = db.execute("SELECT size FROM inline_blobs WHERE digest=?", (digest,)).fetchone()
            if row is None:
                return None
            if row[0] != size_bytes:
                raise ValueError("artifact size failed integrity verification")
            return db.execute("SELECT data FROM inline_blobs WHERE digest=?", (digest,)).fetchone()
        row = self._query(query)
        if row is None:
            return None
        content = row[0]
        if not isinstance(content, bytes) or len(content) != size_bytes:
            raise ValueError("artifact size failed integrity verification")
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("artifact hash failed integrity verification")
        return content

    def usage(self) -> tuple[int, int]:
        """(bytes, rows) this table holds, from its totals row; (0, 0) before the first row."""
        row = self._query(lambda db: db.execute("SELECT bytes,rows FROM inline_totals WHERE singleton=1").fetchone())
        return (0, 0) if row is None else (row[0], row[1])

    # ---- the start check (same contract as the capacity ledger's, Source277) ----

    @staticmethod
    def _check(db):
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise ValueError("unrecognized inline artifact database")
        if db.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            raise ValueError("inline artifact database cannot return deleted space (auto_vacuum is not incremental)")
        total, rows = db.execute("SELECT bytes,rows FROM inline_totals WHERE singleton=1").fetchone()
        actual = db.execute(AUDIT_QUERY).fetchone()
        if tuple(actual) != (total, rows) or min(total, rows) < 0:
            raise _InconsistentInline(INCONSISTENT_INLINE)

    def _verify(self):
        # Local import: the ledger module imports nothing from here, and its timing knobs stay the one source.
        from . import harness_artifact_capacity as ledger
        failure = "inline evidence check stopped before finishing"
        try:
            while True:
                try:
                    db = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True,
                                         timeout=ledger.LEDGER_LOCK_TIMEOUT_SECONDS)
                    try:
                        db.execute("BEGIN")  # one snapshot under a read lock; a writer is never blocked
                        try:
                            self._check(db)
                        finally:
                            db.rollback()
                    finally:
                        db.close()
                    failure = None
                    break
                except sqlite3.OperationalError as error:
                    if (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF not in (sqlite3.SQLITE_BUSY,
                                                                                    sqlite3.SQLITE_LOCKED):
                        raise
                time.sleep(ledger.LEDGER_BUSY_RETRY_SECONDS)
        except _InconsistentInline:
            failure = INCONSISTENT_INLINE
        except Exception as error:  # noqa: BLE001 - recorded; every later write refuses with it
            failure = f"inline evidence could not be verified ({type(error).__name__})"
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
        return not self._verified.is_set()

    def on_verification_failed(self, listener) -> None:
        with self._listener_lock:
            if not self._verified.is_set():
                self._listeners.append(listener)
                return
            failure = self._failure
        if failure is not None:
            listener(failure)

    def checked(self) -> str | None:
        """The start check's failure, or None; waits for it as long as the ledger's check is waited for."""
        from . import harness_artifact_capacity as ledger
        if not self._verified.wait(ledger.LEDGER_VERIFY_WAIT_SECONDS):
            raise ledger.HarnessArtifactLedgerUnverified(
                "The evidence ledger is still being checked after a start; nothing was written. Try again shortly.")
        return self._failure

    # ---- writes ----

    def _fits_file_limit(self, db, size: int) -> bool:
        """Under the write lock: rows only while each file stays under half this process's file size limit after
        this commit (the self-build box allows 1 MiB a file; a write past it fails as a disk I/O error). Above it,
        the store writes a file. Counted in pages from the WAL's own frame counts, not the WAL's high-water size.
        The PASSIVE checkpoint costs a write per put, but only in a process with a file limit (the boxed self-build
        children); the app has none and returns above. Dropping it would let a commit fail at the limit."""
        limit = _file_size_limit()
        if limit is None:
            return True
        db.execute(f"PRAGMA wal_autocheckpoint={_wal_checkpoint_pages()}")  # a setrlimit after open is seen here
        page = db.execute("PRAGMA page_size").fetchone()[0]
        _, log_frames, checkpointed = db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        log_frames, checkpointed = max(log_frames, 0), max(checkpointed, 0)
        pages = size // page + 6  # leaf and overflow pages for the row, both indexes, the totals row, one interior
        wal_bytes = _WAL_HEADER_BYTES + (log_frames + pages) * (page + _FRAME_HEADER_BYTES)
        main_bytes = self.path.stat().st_size + (log_frames - checkpointed + pages) * page
        return max(wal_bytes, main_bytes) < limit // 2

    def _writer(self):
        if self._writer_db is None:
            if self._existing() is None:
                self._initialize()
            self._writer_db = self._open_writer(self.path)
        return self._writer_db

    def _initialize(self) -> None:
        if os.name == "nt":
            self._publish_new()  # Windows rename refuses an existing destination.
            return

        # Keep the lock inode stable across waiters. Closing the descriptor releases the lock.
        lock = self.path.with_name(f".{self.path.name}.init.lock")
        descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("inline artifact initialization lock must be a regular file")
            deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
            while not _try_lock_descriptor(descriptor):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("timed out waiting for inline artifact database initialization")
                time.sleep(min(0.01, remaining))
            if self._existing() is None:
                self._publish_new()
        finally:
            os.close(descriptor)

    def _publish_new(self) -> None:
        descriptor, name = tempfile.mkstemp(dir=self.root, prefix=f".{self.path.name}.init-")
        temporary = Path(name)
        sidecars = tuple(Path(f"{temporary}{suffix}") for suffix in ("-wal", "-shm", "-journal"))
        try:
            os.close(descriptor)
            with closing(self._open_writer(temporary)) as db:
                if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0, 0, 0):
                    raise ValueError("inline artifact initialization could not checkpoint its schema")
            if any(path.exists() for path in sidecars):
                raise ValueError("inline artifact initialization left SQLite sidecars")
            with temporary.open("r+b") as stream:
                os.fsync(stream.fileno())
            try:
                if os.name == "nt":
                    os.rename(temporary, self.path)
                else:
                    os.link(temporary, self.path)
            except OSError as error:
                if self._existing() is not None:
                    return
                if os.name == "nt" or error.errno not in (
                    errno.EACCES, errno.EMLINK, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.EXDEV
                ):
                    raise
                # The POSIX initializer holds the same lock for link and replace.
                os.replace(temporary, self.path)
            if os.name != "nt":
                directory = os.open(self.root, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            for path in (*sidecars, temporary):
                path.unlink(missing_ok=True)

    def _open_writer(self, path: Path):
        db = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True, timeout=_LOCK_TIMEOUT_SECONDS,
                             isolation_level=None, check_same_thread=False)
        try:
            if os.name != "nt":
                os.chmod(path, 0o600)
            db.execute("PRAGMA page_size=4096")  # takes effect only when the file is new
            # Before the first table, so deleting rows later returns space with PRAGMA incremental_vacuum; changing
            # it on an existing database needs a full VACUUM.
            db.execute("PRAGMA auto_vacuum=INCREMENTAL")
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise ValueError("inline artifact database could not use WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT_BYTES}")
            db.execute(f"PRAGMA wal_autocheckpoint={_wal_checkpoint_pages()}")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            try:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                        raise ValueError("unrecognized inline artifact database")
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("PRAGMA user_version=1")
                elif version != 1:
                    raise ValueError("unsupported inline artifact database version")
                elif db.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                    raise ValueError("inline artifact database cannot return deleted space "
                                     "(auto_vacuum is not incremental)")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        except BaseException:
            db.close()
            raise
        return db

    def close(self) -> None:
        """Close tracked writer and per-thread reader connections cleanly."""
        with self._write_lock:
            writer = self._writer_db
            self._writer_db = None
            if writer is not None:
                try:
                    if writer.in_transaction:
                        writer.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                writer.close()
        with self._reader_lock:
            readers = list(self._reader_dbs.values())
            self._reader_dbs.clear()
            old_readers = self._readers
            self._readers = threading.local()
        del old_readers
        for reader in readers:
            _close_sqlite_quietly(reader)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def put(self, digest: str, content: bytes, *, ledger) -> bool:
        """Hold content as one row and return True. Equal content already held returns True; different bytes under
        its digest refuse. False sends the caller to the file path: this process's file size limit leaves no room,
        or the row does not fit the budget. The file path's reserve() counts rows too, so the budget still holds,
        and it reuses a reservation the ledger already has for this digest (an interrupted publication or an
        adopted legacy file) instead of charging the same content twice."""
        if not 1 <= len(content) <= INLINE_LIMIT_BYTES:
            raise ValueError("inline artifact content is outside the row bound")
        failure = self.checked()
        if failure is not None:
            raise ValueError(failure)
        # Before any lock here: the ledger's file total comes from memory (re-read only when its file changed), and
        # it waits for and honours the ledger's own start check, so a failed ledger stops rows too.
        ledger_bytes = ledger.reserved_bytes()
        with self._write_lock:
            db = self._writer()
            fits_file_limit = self._fits_file_limit(db, len(content))
            db.execute("BEGIN IMMEDIATE" if fits_file_limit else "BEGIN")
            try:
                held = db.execute("SELECT size,data FROM inline_blobs WHERE digest=?", (digest,)).fetchone()
                if held is not None:
                    if held[0] != len(content) or held[1] != content:
                        raise ValueError("existing artifact content failed integrity verification")
                    db.execute("ROLLBACK")
                    return True
                if not fits_file_limit:
                    db.execute("ROLLBACK")
                    return False
                total = db.execute("SELECT bytes FROM inline_totals WHERE singleton=1").fetchone()[0]
                # Overshoot bound: the ledger total can miss file reservations committed since it was read, at most
                # one in-flight file (2 MiB or less) per concurrent file writer. Never unbounded.
                if ledger_bytes + total + len(content) > ledger.max_bytes:
                    db.execute("ROLLBACK")
                    return False
                db.execute("INSERT INTO inline_blobs (digest,size,created_ns,data) VALUES (?,?,?,?)",
                           (digest, len(content), time.time_ns(), content))
                db.execute("UPDATE inline_totals SET bytes=bytes+?,rows=rows+1 WHERE singleton=1", (len(content),))
                db.execute("COMMIT")  # one WAL append and one fsync (synchronous=FULL)
                return True
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
