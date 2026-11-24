"""Source283: a read-only preview of what a storage cleanup could free. Nothing is moved, released or deleted.

It answers two questions for the System page and for Rocko (orchestrator read action `retention_preview`):
1. Harness evidence that nothing read names ("orphans"): every blob file and side-table row whose digest appears in
   no file that was read (any 64-hex token counts, bare or in a reference: over-keeping is the safe error), nor inside
   a named blob (the closure). The count is an upper bound. Its `scope` is "partial" whenever any place was not read,
   and the places are listed: it is never a delete list.
2. Old whole-file copies AR keeps beside its stores (migration and retired copies), with size, modification time and
   the transaction their name gives. AR never opens files with these names.

Every top-level entry of the state root has a registered disposition (FOLDERS). Only "scan" and "walk" folders are
read: "scan" reads database files one and two levels down, "walk" reads every regular file. credentials/, secrets/
and the CLI login homes are never opened, checked again at the one place a file is opened. Symbolic links are never
followed: a registered folder that is a link, or an entry not in the table, makes the run incomplete, so a store
added later is reported, not silently skipped. Hard links into a never-read folder are out of scope for a preview.
The deadline makes the run incomplete too: no totals and no copy list from an unfinished run.
Source287: another volume mounted in the state root (a mount point in /proc/self/mountinfo, or another device) is
never opened. On or inside a folder registered as read it is listed under not_read and the count is partial; on a
folder registered as not read it is listed under never_read; a mounted blob-store shard makes the run incomplete.
When the top-level pass already makes the run incomplete, it stops there.
"Read only" covers every store it reads; the run writes one operation-log row (counts only).
One background thread per state root, started on request; the last result stays in memory until AR restarts.
Special cases added: none (the folder table is the registered source list, with a test per disposition)."""
from __future__ import annotations

import contextlib
import fnmatch
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

SCAN, WALK, NOT_READ, COPIES, NEVER, EMPTY_OK = "scan", "walk", "not_read", "copies", "never", "empty_ok"
PACK_STORAGE = "model and pack storage, attached at start"
DISPOSITIONS = frozenset((SCAN, WALK, NOT_READ, COPIES, NEVER, EMPTY_OK))
# Each top-level folder of the state root: what the preview does with it, and why.
FOLDERS = {
    "harness": (SCAN, "the harness's own stores; the evidence itself and the CLI homes are handled apart"),
    "product": (SCAN, "operation identities"), "resources": (SCAN, "resource accounting"),
    "awareness": (SCAN, "history and the execution archive index"), "observability": (SCAN, "the operation log"),
    "canvases": (SCAN, ""), "connectors": (SCAN, ""), "controls": (SCAN, ""), "hosted-media": (SCAN, ""),
    "identity": (SCAN, ""), "inference-fleet": (SCAN, ""), "ingress": (SCAN, ""), "jobs": (SCAN, ""),
    "learning": (SCAN, ""), "lifecycle": (SCAN, ""), "lm-studio": (SCAN, ""), "settings": (SCAN, ""),
    "workspaces": (SCAN, ""),
    "creator": (WALK, ""), "ecosystem": (WALK, ""), "gateway": (WALK, ""), "maintenance": (WALK, ""),
    "managed": (WALK, ""), "output": (WALK, ""), "private-results": (WALK, ""), "projects": (WALK, ""),
    "qa": (WALK, ""), "recovery-inbox": (WALK, ""), "rootfs-component-reviews": (WALK, ""),
    "rootfs-lifecycle": (WALK, ""),
    "backups": (COPIES, "whole-file copies made by migrations"),
    "credentials": (NEVER, "provider credentials"), "secrets": (NEVER, "engine secrets"),
    "application-updates": (NOT_READ, "staged application updates, about 9,000 files"),
    "artifacts": (NOT_READ, "the media library, a separate store"),
    "component-updates": (NOT_READ, "staged component downloads"), "components": (NOT_READ, "installed components"),
    "dev-tests": (NOT_READ, "test scratch"), "engines": (NOT_READ, "engine binaries"),
    "models": (NOT_READ, "model weights"),
    "qualification": (NOT_READ, "qualification copies of the source, about 30,000 files"),
    "self-build": (NOT_READ, "self-build source copies, about 140,000 files"),
    "component-pack-views": (NEVER, PACK_STORAGE), "content": (NEVER, PACK_STORAGE), "workflows": (EMPTY_OK, ""),
}
NEVER_UNDER = ("credentials", "secrets", "harness/native-cli")  # Never opened, at any depth.
INVENTORY = ("harness/artifacts",)  # The evidence itself: inventoried, not read as references.
# Whole-file copies beside live stores, by folder: AR never opens files with these names.
COPY_RULES = (("resources", "*.sqlite3.retired-*"), ("resources", "*.sqlite3.before-*"),
              ("harness", "*.sqlite3.before-*"), ("backups", "*"))
DATABASE = re.compile(r"\.(sqlite3|db)(-wal)?$")
DIGEST = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
TRANSACTION = re.compile(r"before-([a-z]+\d+)|([a-z]+\d+)-before")
CHUNK = 8 << 20
DEFAULT_DEADLINE_SECONDS = 900.0
SAMPLE = 50


class _Deadline(Exception):
    pass


class _StopEarly(Exception):
    """The run is already incomplete, so totals can't be shown: stop before reading."""


OTHER_VOLUME = "another volume is mounted here (such as model or pack storage); not harness storage"
MOUNTINFO = Path("/proc/self/mountinfo")


def _never(relative: str) -> bool:
    return any(relative == root or relative.startswith(root + "/") for root in NEVER_UNDER)


def _excluded(relative: str) -> bool:
    """Never read, or the evidence itself (inventoried, not read as references)."""
    return _never(relative) or any(relative == root or relative.startswith(root + "/") for root in INVENTORY)


def _tokens(path: Path, relative: str, out: set, budget, known) -> int:
    """Every 64-hex token in one file that is a known digest, read in chunks with an overlap; returns the bytes read.
    Only inventory digests are kept, so memory stays bounded by the inventory, not by what a log happens to hold."""
    if _never(relative):  # A second check at the only place that opens a file.
        raise PermissionError(f"retention preview must never read {relative}")
    read = 0
    tail = b""
    with open(path, "rb", buffering=0) as handle:
        while True:
            budget()
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            read += len(chunk)
            data = tail + chunk
            out.update(token for token in (m.group().decode() for m in DIGEST.finditer(data)) if token in known)
            tail = data[-63:]
        if hasattr(os, "posix_fadvise"):  # A one-off scan; leave the page cache to the running app.
            os.posix_fadvise(handle.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return read


def _files(directory: str, *, depth: int | None, budget, wanted=lambda name: True, prune=lambda path: False):
    """Regular files under a real directory, never through a symbolic link; depth 1 is the directory itself. A pruned
    directory is not even listed."""
    pending = [(directory, 1)]
    while pending:
        current, level = pending.pop()
        with os.scandir(current) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                budget()
                if entry.is_dir(follow_symlinks=False):
                    if (depth is None or level < depth) and not prune(entry.path):
                        pending.append((entry.path, level + 1))
                elif entry.is_file(follow_symlinks=False) and wanted(entry.name):
                    yield entry


def _mount_points(mountinfo: Path) -> set[str]:
    """Every mount point the kernel lists (field 5 of mountinfo, octal escapes undone). A bind mount from the same
    device is a mount point too, which comparing devices alone would miss. No table (not Linux): an empty set."""
    try:
        text = Path(mountinfo).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    points = set()
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) > 4:
            points.add(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), fields[4]))
    return points


def retention_preview(state_root: Path, artifact_root: Path, *, deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
                      clock=time.monotonic, mountinfo: Path = MOUNTINFO) -> dict:
    """What a cleanup could free, read only. See the module note for the rules."""
    state_root, artifact_root = Path(state_root), Path(artifact_root)
    mounts, root_device = _mount_points(mountinfo), os.stat(state_root).st_dev

    def other_volume(path: str, device: int, base: int = root_device) -> bool:
        return device != base or os.path.realpath(path) in mounts
    started, wall = clock(), time.time_ns()
    incomplete: list[str] = []
    phases: dict[str, float] = {}

    def budget():
        if clock() - started > deadline_seconds:
            raise _Deadline

    def phase(name, since):
        phases[name] = round(clock() - since, 1)
        return clock()

    named: set[str] = set()
    checked, not_read, never, copies = [], [], [], []
    databases = files_read = bytes_read = loose = 0
    copies_done = False
    orphans = None
    blobs: dict[str, tuple[int, int, str]] = {}  # digest -> (size, time, "file"|"row")
    allocated: set[str] = set()
    live: set[str] = set()
    try:
        # 1. Every top-level entry against the table. Only real directories found here are ever read.
        real: dict[str, str] = {}
        with os.scandir(state_root) as entries:
            top = sorted(entries, key=lambda e: e.name)
        for entry in top:
            budget()
            disposition, reason = FOLDERS.get(entry.name, (None, ""))
            if entry.is_symlink():
                incomplete.append(f"{'registered folder' if disposition else 'entry'} is a symbolic link: {entry.name}")
                continue
            if not entry.is_dir(follow_symlinks=False):
                if DATABASE.search(entry.name):
                    incomplete.append(f"unregistered database at the state root: {entry.name}")
                loose += 1
                continue
            volume = other_volume(entry.path, entry.stat(follow_symlinks=False).st_dev)
            if disposition is None:
                incomplete.append(f"unregistered folder: {entry.name}" + (f" ({OTHER_VOLUME})" if volume else ""))
                continue
            if volume:
                # Never opened. A folder registered as read can hold references: skipping it makes the count partial.
                if disposition in (SCAN, WALK, COPIES):
                    not_read.append(dict(folder=entry.name, reason=OTHER_VOLUME))
                elif disposition == NOT_READ:
                    not_read.append(dict(folder=entry.name, reason=reason))
                else:
                    never.append(dict(folder=entry.name, reason=reason or OTHER_VOLUME))
                continue
            real[entry.name] = entry.path
            if disposition == NEVER:
                never.append(dict(folder=entry.name, reason=reason))
            elif disposition == NOT_READ:
                not_read.append(dict(folder=entry.name, reason=reason))
            elif disposition == EMPTY_OK:
                with os.scandir(entry.path) as inside:
                    if any(True for _ in inside):
                        incomplete.append(f"a folder registered as empty has entries: {entry.name}")
        if incomplete:
            raise _StopEarly
        mark = clock()
        copy_paths: set[str] = set()
        for folder, pattern in COPY_RULES:
            if folder in real:
                for item in _files(real[folder], depth=1, budget=budget,
                                   wanted=lambda name, pattern=pattern: fnmatch.fnmatch(name, pattern)):
                    copy_paths.add(item.path)
        for path in sorted(copy_paths):
            info = os.lstat(path)
            match = TRANSACTION.search(os.path.basename(path))
            copies.append(dict(path=Path(path).relative_to(state_root).as_posix(), bytes=info.st_size,
                               modified_at_ms=info.st_mtime_ns // 1_000_000,
                               transaction=(match.group(1) or match.group(2)) if match else None))
        copies_done = True
        # 2. The inventory: blob files, side-table rows, and the ledger's allocations.
        prefix_root = artifact_root / "blobs" / "sha256"
        inodes: dict[str, int] = {}

        def shard_mounted(path: str) -> bool:
            # A blob-store shard on another volume: the inventory would be read across it, so the run stops.
            if not other_volume(path, os.lstat(path).st_dev, base=os.stat(prefix_root).st_dev):
                return False
            shard = Path(path).relative_to(artifact_root).as_posix()
            incomplete.append(f"another volume is mounted in the blob store: {shard}")
            raise _StopEarly
        if prefix_root.is_dir() and not prefix_root.is_symlink():
            for item in _files(str(prefix_root), depth=2, budget=budget, prune=shard_mounted,
                               wanted=lambda name: re.fullmatch("[0-9a-f]{64}", name) is not None):
                info = item.stat(follow_symlinks=False)
                blobs[item.name] = (info.st_size, info.st_mtime_ns, "file")
                inodes[item.name] = item.inode()

        def _ro(name):
            return contextlib.closing(
                sqlite3.connect(f"{(artifact_root / name).as_uri()}?mode=ro", uri=True, timeout=10))

        if (artifact_root / "capacity.sqlite3").is_file():
            with _ro("capacity.sqlite3") as ledger:
                for (digest,) in ledger.execute("SELECT digest FROM allocations"):
                    budget()
                    allocated.add(digest)
        children: dict[str, set] = {}
        if (artifact_root / "inline.sqlite3").is_file():
            with _ro("inline.sqlite3") as inline:
                for digest, size, created in inline.execute("SELECT digest, size, created_ns FROM inline_blobs"):
                    budget()
                    blobs.setdefault(digest, (size, created, "row"))
                for digest, data in inline.execute("SELECT digest, data FROM inline_blobs"):  # now the inventory is whole
                    budget()
                    children[digest] = {token for token in (m.group().decode() for m in DIGEST.finditer(bytes(data)))
                                        if token in blobs}
        mark = phase("inventory", mark)
        # 3. What names them: the registered folders only, through the real directories found in step 1.
        for folder in sorted(real):
            disposition = FOLDERS[folder][0]
            if disposition not in (SCAN, WALK):
                continue
            checked.append(folder)
            scan = disposition == SCAN

            def crossed(path: str) -> bool:
                # A volume mounted inside a read folder is skipped: a place that can hold references was not read.
                if not other_volume(path, os.lstat(path).st_dev):
                    return False
                not_read.append(dict(folder=Path(path).relative_to(state_root).as_posix(), reason=OTHER_VOLUME))
                return True
            for item in _files(real[folder], depth=2 if scan else None, budget=budget,
                               wanted=(lambda name: DATABASE.search(name) is not None) if scan else (lambda name: True),
                               prune=lambda path: _excluded(Path(path).relative_to(state_root).as_posix())
                               or crossed(path)):
                relative = Path(item.path).relative_to(state_root).as_posix()
                # Copies are never read as references: in scan folders their names never end like a database, and
                # backups/ is not scanned (the copies test keeps a blob named only by a copy an orphan).
                if _excluded(relative):
                    continue
                bytes_read += _tokens(Path(item.path), relative, named, budget, blobs)
                files_read += 1
                databases += scan
        mark = phase("stores", mark)
        # 4. The closure: what a named blob names is named too. Files are read in inode order, which on a spinning
        # disk is close to their order on disk (the first live run spent most of its time seeking).
        live = {digest for digest in named if digest in blobs}
        queue = sorted(live, key=lambda d: inodes.get(d, 0), reverse=True)
        while queue:
            budget()
            digest = queue.pop()
            if digest not in children:
                kids: set = set()
                path = prefix_root / digest[:2] / digest
                relative = path.relative_to(state_root).as_posix() if path.is_relative_to(state_root) else path.name
                bytes_read += _tokens(path, relative, kids, budget, blobs)
                files_read += 1
                children[digest] = kids
            fresh = [kid for kid in children[digest] if kid not in live]
            live.update(fresh)
            queue.extend(sorted(fresh, key=lambda d: inodes.get(d, 0), reverse=True))
        phase("closure", mark)
        orphans = sorted(digest for digest in blobs if digest not in live)
    except _Deadline:
        incomplete.append(f"stopped at the {deadline_seconds:.0f} s deadline")
        orphans = None
    except _StopEarly:
        orphans = None
    complete = not incomplete
    days: dict[str, int] = {}
    if complete:
        for digest in orphans:
            day = time.strftime("%Y-%m-%d", time.gmtime(blobs[digest][1] / 1e9))
            days[day] = days.get(day, 0) + 1
    return dict(
        schema_version=1, status="complete" if complete else "incomplete", incomplete_reasons=incomplete,
        started_at_ms=wall // 1_000_000, seconds=round(clock() - started, 1), phase_seconds=phases, mutates=False,
        # Totals only from a finished run with every place registered: a partial count is never shown as a total.
        orphans=None if not complete else dict(
            scope="partial" if not_read else "every folder", count=len(orphans),
            bytes=sum(blobs[d][0] for d in orphans),
            files=sum(blobs[d][2] == "file" for d in orphans), rows=sum(blobs[d][2] == "row" for d in orphans),
            unallocated_files=sum(blobs[d][2] == "file" and d not in allocated for d in orphans),
            by_day=dict(sorted(days.items())),
            sample=[dict(digest=d, bytes=blobs[d][0], where=blobs[d][2], day=time.strftime(
                "%Y-%m-%d", time.gmtime(blobs[d][1] / 1e9)), allocated=d in allocated) for d in orphans[:SAMPLE]]),
        blobs=len(blobs) if complete else None, named=len(live) if complete else None,
        copies=copies if copies_done and complete else [],
        copies_bytes=sum(item["bytes"] for item in copies) if copies_done and complete else 0,
        copies_note="AR does not open files with these names. Moving or deleting one is your decision.",
        checked=dict(folders=checked, files=files_read, databases=databases, bytes_read=bytes_read,
                     scan_rule="database files one and two levels down in scan folders; every file in walk folders"),
        not_read=not_read, loose_files_not_read=loose,
        never_read=never + [dict(folder="harness/native-cli", reason="CLI login homes")],
    )


class _Runner:
    """One background preview per state root; the last result stays in memory until AR restarts."""

    def __init__(self):
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.started_at_ms: int | None = None
        self.last: dict | None = None
        self.error: str | None = None
        self.failed_at_ms: int | None = None

    def status(self) -> dict:
        with self.lock:
            running = self.thread is not None and self.thread.is_alive()
            # A failure keeps the previous result and says so, so the page never shows an old result as current.
            return dict(schema_version=1, running=running, started_at_ms=self.started_at_ms if running else None,
                        last=self.last, error=self.error, failed_at_ms=self.failed_at_ms if self.error else None)


_RUNNERS: dict[str, _Runner] = {}
_RUNNERS_LOCK = threading.Lock()


def preview_status(state_root: Path, artifact_root: Path, *, start: bool = False, log=None, **options) -> dict:
    """The last result and whether one is running; with start, begins one unless one is already running."""
    key = str(Path(state_root))
    with _RUNNERS_LOCK:
        runner = _RUNNERS.setdefault(key, _Runner())
    if start:
        with runner.lock:
            if runner.thread is None or not runner.thread.is_alive():
                def run():
                    try:
                        result, error = retention_preview(state_root, artifact_root, **options), None
                    except Exception as failure:  # noqa: BLE001 - shown on the page; the preview changes nothing
                        result, error = None, type(failure).__name__
                    with runner.lock:
                        runner.last = result if result is not None else runner.last
                        runner.error = error
                        runner.failed_at_ms = time.time_ns() // 1_000_000 if error else None
                    _report(log, result, error)

                runner.started_at_ms = time.time_ns() // 1_000_000
                runner.thread = threading.Thread(target=run, name="retention-preview", daemon=True)
                runner.thread.start()
    return runner.status()


def _report(log, result, error) -> None:
    if log is None:
        from . import model_call_watch
        log = model_call_watch._log
    if log is None:
        return
    orphans = (result or {}).get("orphans") or {}
    try:
        log.emit(level="INFO", event_type="harness.retention_preview", component="harness.retention-preview",
                 message="Storage cleanup preview finished; nothing was changed",
                 details=dict(status=(result or {}).get("status", "failed"), error=error,
                              seconds=(result or {}).get("seconds"), orphan_count=orphans.get("count"),
                              orphan_bytes=orphans.get("bytes"), orphan_scope=orphans.get("scope"),
                              copies=len((result or {}).get("copies", ())),
                              copies_bytes=(result or {}).get("copies_bytes")),
                 outcome="succeeded" if error is None else "failed", durable=True)
    except Exception:  # noqa: BLE001 - a report only
        pass
