"""Recover only SQLite corruption in the rebuildable, shared history index."""
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4


def _corrupt(error):
    return getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def open_history_index(path, open_checked, on_recovery=None):
    try:
        return open_checked()
    except sqlite3.DatabaseError as error:
        if not _corrupt(error):
            raise

    # Both archives and external readers use this same interprocess lock only on corruption.
    with closing(sqlite3.connect(str(path) + ".recovery-lock", timeout=5)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        try:
            return open_checked()  # A peer may already have replaced the bad file.
        except sqlite3.DatabaseError as error:
            if not _corrupt(error):
                raise
            # Keep the confirmed SQLite error as context if preserving the damaged file fails.
            date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            saved = path.with_name(f"{path.name}.corrupt-{date}-{uuid4().hex}")
            # Move sidecars first so a freshly created database cannot replay an old journal.
            moved = []
            try:
                for suffix in ("-journal", "-wal", "-shm"):
                    sidecar = path.with_name(path.name + suffix)
                    if sidecar.exists():
                        target = saved.with_name(saved.name + suffix)
                        sidecar.rename(target)
                        moved.append((sidecar, target))
                path.rename(saved)
            except BaseException:
                for original, target in reversed(moved):
                    try:
                        target.rename(original)
                    except OSError:
                        pass
                raise
        result = open_checked()
        if on_recovery is None:
            logging.getLogger(__name__).warning("Damaged history index preserved at %s", saved)
        else:
            on_recovery(saved)
        return result
