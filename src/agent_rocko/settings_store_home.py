"""One home on the state disk for small settings stores, with a one-time carry-over from models/.

These stores were first filed under <state_root>/models/, which on a real installation is the separate models disk:
left out of the state backup and apart from the keys vault. They now live in <state_root>/settings/ and are read and
written only there. The old file is never changed (a rolled-back older build still finds its settings): it is opened
read-only, or, when an older build died mid-save and left a hot journal, the pair is copied and recovered privately.
Data is installed with SQLite's backup API, so SQLite's own locking and journal cover every user of the new file.

A marker beside the new store records a versioned digest of the saved rows taken, and the models disk they came from.
When the old file's saved rows later differ on that same disk (an older build saved after a rollback), they are taken
again and the superseded new store is kept as a dated side copy. "Saved" means rows in the store's own change table,
never "the file exists": a store created while the models disk was away is empty and does not block the carry-over.

It relies on two things: in a start, the carry-over runs before any other user of the new store exists (the settings
reader of the start script constructs these stores first), and the start script has already verified the models mount.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .log_failure_note import note_failure


DIGEST_VERSION = 1
BACKUP_SECONDS = 30.0  # A copy blocked by another connection's lock fails loudly after this, never hangs a start.
_SHA256 = re.compile(r"[0-9a-f]{64}")
_UNAVAILABLE = object()
_mounted = os.path.ismount
_checked: set[str] = set()  # New-store paths already settled in this process: later constructions cost nothing.
_thread_lock = threading.Lock()


class SettingsCarryOverError(RuntimeError):
    """The old store could not be carried over. The old file is never changed."""


def settings_store_path(state_root, name, *, saved_table):
    """`<state_root>/settings/<name>`, once the store saved at `<state_root>/models/<name>` has been carried there.

    `saved_table` is the store's table that gains a row with every save."""
    root = Path(os.path.abspath(os.fspath(state_root)))
    path = root / "settings" / name
    key = os.fspath(path)
    if key not in _checked:
        with _thread_lock:
            if key not in _checked and _carry_over(root, name, saved_table):
                _checked.add(key)
    return path


def _carry_over(root, name, saved_table):
    """True when this store is settled for the life of the process."""
    old, new = root / "models" / name, root / "settings" / name
    marker = new.with_name(name + ".carry-over.json")
    stage = ["reading the old store"]
    try:
        disk = _models_disk(root)
        if disk is _UNAVAILABLE:
            return False  # models/ is only the underlay of an unmounted models disk: decide nothing yet.
        if not _regular(old):
            return True
        with _source(old, new, recover=False) as source:
            if source is not None and _decide(source, new, marker, disk, saved_table)[0] is None:
                return True
        _folder(new.parent)
        with _locked(new.with_name(name + ".carry-over.lock")), _source(old, new, recover=True) as source:
            # Decide again under the lock: another process may have finished the carry-over meanwhile.
            action, digest = _decide(source, new, marker, disk, saved_table)
            if action is not None:
                _act(action, digest, source, old, new, marker, disk, saved_table, stage)
        return True
    except (sqlite3.Error, OSError, ValueError) as exc:
        _notice("settings_store_home.carry_over_failed", "settings_carry_over_failed",
                "Saved settings could not be carried over from the models folder; the old file was not changed, "
                "and this store will not open until it is resolved.", new, error=exc, outcome="failed")
        raise SettingsCarryOverError(f"Saved settings at {old} could not be carried over to {new} while "
                                     f"{stage[0]}: {exc}. The old file was not changed.") from exc


def _models_disk(root):
    """None for a plain models folder, the identity of the models disk, or _UNAVAILABLE when that disk is not
    mounted (or its configuration cannot be read): then models/ is not trusted."""
    try:
        value = json.loads((root / "model-storage.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return _UNAVAILABLE
    if not isinstance(value, dict) or not isinstance(value.get("roots"), list):
        return _UNAVAILABLE
    if "models" not in value["roots"]:
        return None
    identity = {"volume_id": value.get("volume_id"), "filesystem_uuid": value.get("filesystem_uuid")}
    if not all(isinstance(part, str) for part in identity.values()) or not _mounted(root / "models"):
        return _UNAVAILABLE
    return identity


def _decide(source, new, marker, disk, saved_table):
    """(action, digest of the old store's saved rows), or (None, None) when there is nothing to do."""
    old_saved, old_sha256 = _saved(source, saved_table)
    state, recorded, recorded_disk = _recorded(marker, new)
    if state == "foreign":
        return None, None
    if state == "known" and (recorded_disk != disk or not old_saved):
        return None, None  # Another disk's store never replaces these settings.
    if state == "known" and recorded == old_sha256:
        # Taken before; only a lost new store (a restore without it) is carried again.
        return (None, None) if _any_saved(new, saved_table) else ("copy", old_sha256)
    if not old_saved:
        return "record", old_sha256  # Nothing to take; a later save by an older build is then noticed.
    new_saved, new_sha256 = _facts(new, saved_table) if _regular(new) else (False, None)
    if not new_saved:
        return "copy", old_sha256
    if new_sha256 == old_sha256:
        return "record", old_sha256  # The copy is installed; a crash came before its marker.
    return ("keep" if state is None else "replace"), old_sha256


def _act(action, digest, source, old, new, marker, disk, saved_table, stage):
    superseded = None
    for leftover in (".carry-over-tmp", ".carry-over-tmp-journal", ".carry-over-side-tmp", ".carry-over-side-tmp-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(new.with_name(new.name + leftover))  # Private files a crash left behind.
    if action in ("copy", "replace"):
        stage[0] = "copying the old store"
        temporary = new.with_name(new.name + ".carry-over-tmp")
        _snapshot(source, temporary)
        saved, digest = _facts(temporary, saved_table)
        if not saved:
            raise ValueError("the carried copy has no saved rows")
        if action == "replace":
            stage[0] = "keeping a side copy of the newer store"
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            superseded = new.with_name(new.name + ".superseded-" + stamp)
            partial = new.with_name(new.name + ".carry-over-side-tmp")
            with contextlib.closing(_connect(new, "rw")) as current:
                _snapshot(current, partial)
            os.replace(partial, superseded)  # A finished private copy, never a live database.
            _sync(new.parent, folder=True)
        stage[0] = "installing the copy in the settings folder"
        with contextlib.closing(_connect(temporary, "ro")) as copy:
            with contextlib.closing(sqlite3.connect(new, timeout=5, isolation_level=None)) as target:
                target.execute("PRAGMA synchronous=FULL")
                _backup(copy, target)  # In place: SQLite locks and journals the live file.
        if _facts(new, saved_table)[1] != digest:
            raise ValueError("the installed store differs from its checked copy")
        os.unlink(temporary)
    stage[0] = "writing the carry-over marker"
    _record(marker, {"schema_version": 1, "digest_version": DIGEST_VERSION, "source": "models/" + old.name,
                     "source_sha256": digest, "models_disk": disk, "outcome": action,
                     "superseded": None if superseded is None else superseded.name,
                     "recorded_at": datetime.now(timezone.utc).isoformat()})
    if action == "keep":
        _notice("settings_store_home.kept_newer", "settings_kept_newer",
                "Settings saved in the models folder differ from newer settings already in the settings folder; "
                "the newer ones were kept and the older file was left untouched.", new)
    elif action == "replace":
        _notice("settings_store_home.taken_again", "settings_taken_again",
                "An older build saved settings to the models folder after they were carried over; they were taken "
                "again and the replaced settings were kept as a dated side copy.", superseded)


def _regular(path):
    try:
        mode = os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False
    if not stat.S_ISREG(mode):
        raise ValueError(f"{path} must be a regular file")
    return True


def _connect(path, mode):
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=5, isolation_level=None)


@contextlib.contextmanager
def _source(old, new, *, recover):
    """A connection holding the old store's saved data. Normally the old file opened read-only, which SQLite never
    writes. A hot journal (an older build died mid-save) makes that open fail with SQLITE_READONLY_ROLLBACK; then,
    only with `recover` (under the carry-over lock; else None is yielded), the file and its journal are copied byte
    for byte to private names and the copy is recovered by SQLite. The originals stay untouched, and as the same pair
    recovers the same way every time, repeated starts reach the same digest. Any other error propagates."""
    db = _connect(old, "ro")
    recovered = new.with_name(new.name + ".carry-over-recover")
    pair = (recovered, Path(str(recovered) + "-journal"))
    try:
        try:
            db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorname != "SQLITE_READONLY_ROLLBACK":
                raise
            db.close()
            if not recover:
                yield None
                return
            for path in pair:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)
            shutil.copyfile(old, pair[0])
            shutil.copyfile(Path(str(old) + "-journal"), pair[1])
            db = _connect(recovered, "rw")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("the recovered copy of the old store failed its integrity check")
        db.execute("PRAGMA trusted_schema=OFF")
        yield db
    finally:
        db.close()
        if recover:
            for path in pair:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(path)


def _facts(path, saved_table):
    with contextlib.closing(_connect(path, "rw")) as db:  # Read-write so a hot journal of ours is rolled back.
        db.execute("PRAGMA trusted_schema=OFF")
        return _saved(db, saved_table)


def _any_saved(path, saved_table):
    """The cheap look: does the store at `path` hold any saved row?"""
    if not _regular(path):
        return False
    with contextlib.closing(_connect(path, "rw")) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (saved_table,)).fetchone():
            return False
        return db.execute('SELECT EXISTS(SELECT 1 FROM "%s")' % saved_table.replace('"', '""')).fetchone()[0] == 1


def _backup(source, target):
    """CPython retries a busy backup forever; this one gives up after BACKUP_SECONDS, leaving the target as it was."""
    deadline = time.monotonic() + BACKUP_SECONDS

    def progress(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
            raise TimeoutError("another connection held the database lock for too long")
    source.backup(target, progress=progress)


def _value(value):
    """One explicitly typed, version-independent encoding per SQLite value."""
    if value is None:
        return ["null"]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        return ["real", value.hex()]
    if isinstance(value, str):
        return ["text", value]
    return ["blob", bytes(value).hex()]


def _saved(db, saved_table):
    """(any saved rows, their DIGEST_VERSION digest). Every AR version keeps these stores in DELETE journal mode,
    so committed rows are always in the main file; any other mode is refused rather than read past a -wal file."""
    if str(db.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "delete":
        raise ValueError("the settings store is not in DELETE journal mode")
    quoted = '"%s"' % saved_table.replace('"', '""')
    db.execute("BEGIN")
    try:
        columns = [row[1] for row in db.execute(f"PRAGMA table_info({quoted})")]
        rows = [] if not columns else sorted(
            json.dumps([_value(value) for value in row], ensure_ascii=True, separators=(",", ":"))
            for row in db.execute("SELECT %s FROM %s" % (
                ",".join('"%s"' % column.replace('"', '""') for column in columns), quoted)))
    finally:
        db.execute("ROLLBACK")
    digest = hashlib.sha256(json.dumps({"digest_version": DIGEST_VERSION, "table": saved_table, "columns": columns},
                                       ensure_ascii=True, sort_keys=True).encode() + b"\n")
    for row in rows:
        digest.update(row.encode() + b"\n")
    return bool(rows), digest.hexdigest()


def _snapshot(source, path):
    """A checked, synced copy of the database behind `source`, made with the backup API in a fresh private file."""
    for leftover in (path, Path(str(path) + "-journal")):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(leftover)
    with contextlib.closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as target:
        _backup(source, target)
        if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("the copy failed its integrity check")
    if os.name != "nt":
        os.chmod(path, 0o600)
    _sync(path)


def _recorded(marker, new):
    """(None, None, None) without a marker; ("known", digest, models disk); or ("foreign", None, None) for a marker
    this version cannot read, which never leads to a replacement."""
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None, None
    except (OSError, ValueError):
        value = None
    if isinstance(value, dict) and value.get("digest_version") == DIGEST_VERSION:
        digest, disk = value.get("source_sha256"), value.get("models_disk")
        if (isinstance(digest, str) and _SHA256.fullmatch(digest)
                and (disk is None or (isinstance(disk, dict) and set(disk) == {"volume_id", "filesystem_uuid"}))):
            return "known", digest, disk
    elif isinstance(value, dict) and isinstance(value.get("digest_version"), int):
        return "foreign", None, None  # Written by a newer build: left to it.
    _notice("settings_store_home.marker_unreadable", "settings_marker_unreadable",
            "The settings carry-over marker cannot be read; the settings folder store is used as it is and the "
            "models folder is not taken again.", new)
    return "foreign", None, None


def _record(marker, value):
    temporary = marker.with_name(marker.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(value, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, marker)
    _sync(marker.parent, folder=True)


def _folder(folder):
    if not folder.is_dir():
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        _sync(folder.parent, folder=True)


def _sync(path, *, folder=False):
    if folder and os.name == "nt":
        return  # Windows cannot open a folder to sync it.
    descriptor = os.open(path, os.O_RDONLY if folder else os.O_RDWR)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextlib.contextmanager
def _locked(path):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _notice(event, code, words, path, *, error=None, outcome="degraded"):
    # The first carry-over usually runs in the start script's settings reader, where no app log exists yet.
    note_failure(event, words, component="settings_store_home", error=error, code=code, outcome=outcome,
                 correlation={"store": path.name})
    print(f"Agent Rocko settings: {words} ({path})", file=sys.stderr)


__all__ = ["DIGEST_VERSION", "SettingsCarryOverError", "settings_store_path"]
