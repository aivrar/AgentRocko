"""Source283: a read-only preview of what a storage cleanup could free. Nothing is moved, released or deleted.

It answers two questions for the System page and for Rocko (orchestrator read action `retention_preview`):
1. Harness evidence that nothing read names ("orphans"): every blob file and side-table row whose digest appears in
   no file that was read (any 64-hex token counts, bare or in a reference: over-keeping is the safe error), nor inside
   a named blob (the closure). The count is an upper bound. Its `scope` is "partial" whenever any place was not read,
   and the places are listed: it is never a delete list.
2. Old whole-file copies AR keeps beside its stores (migration and retired copies), with size, modification time and
   the transaction their name gives. AR never opens files with these names.

Every top-level entry of the state root has a registered disposition (FOLDERS), and ABOUT says in plain words what
each folder is and what trims it today; the result lists every folder found with those words. Only "scan" and "walk"
folders are read: "scan" reads database files one and two levels down and in harness/branches/v2,
"walk" reads every regular file.
credentials/, secrets/ and the CLI login homes are never opened, checked again at the one place a file is opened.
Symbolic links are never followed: a registered folder that is a link makes the run incomplete. storage1 (2026-11-23):
a folder not in the table no longer stops the run. It is listed as not recognised with its size (metadata only, never
opened, bounded) and never read, and the count becomes partial, since it may name evidence. So a store added later is
still reported, and the totals are still given. A database file at the top that is not registered counts the same.
A leftover from an old test run (LEFTOVERS) is listed with its size and does not make the count partial only when its
name cannot hide evidence: a regular file on this volume whose name does not look like a database (it is never opened,
and only database-named files can name evidence), or a real folder on this volume whose bounded listing (names and
metadata, no file opened) shows no database file name. Any other entry with a leftover name is treated as not
recognised. Hard links into a never-read folder are out of scope for a preview.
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
import stat
import threading
import time
from pathlib import Path

SCAN, WALK, NOT_READ, COPIES, NEVER, EMPTY_OK = "scan", "walk", "not_read", "copies", "never", "empty_ok"
PACK_STORAGE = "model and pack storage, attached at start"
DISPOSITIONS = frozenset((SCAN, WALK, NOT_READ, COPIES, NEVER, EMPTY_OK))
HOW_READ = {SCAN: "read (its databases)", WALK: "read (every file)", NOT_READ: "not read", COPIES: "old copies listed",
            NEVER: "never opened", EMPTY_OK: "expected empty"}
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
    "apps": (NOT_READ, "installed Rocko Apps and their isolated app data and overlays"),
    "artifacts": (NOT_READ, "the media library, a separate store"),
    "component-updates": (NOT_READ, "staged component downloads"), "components": (NOT_READ, "installed components"),
    "dev-tests": (NOT_READ, "test scratch"), "engines": (NOT_READ, "engine binaries"),
    "models": (NOT_READ, "model weights"),
    "qualification": (NOT_READ, "qualification copies of the source, about 30,000 files"),
    "self-build": (NOT_READ, "self-build source copies, about 140,000 files"),
    "component-pack-views": (NEVER, PACK_STORAGE), "content": (NEVER, PACK_STORAGE), "workflows": (EMPTY_OK, ""),
    # storage1: folders the code writes that were missing here, so every run stopped as incomplete.
    "cli-jobs": (NOT_READ, "CLI agents' job copies and records"), "cli-job-cache": (NOT_READ, "project clone caches"),
    "own-tools-source": (NOT_READ, "a copy of AR's source for own-tools chats"),
    "outputs": (NOT_READ, "music worker output files"),
}
_NOTHING = "nothing trims it"
# storage1: what each folder is and what trims it today, in plain words, for the page and for Rocko. A test keeps
# this and FOLDERS to the same names.
ABOUT = {
    "harness": ("conversations, workflows and agents (the event store), their saved evidence, agent memory, CLI "
                "logins and agent profiles", "nothing trims the history; evidence is never reclaimed automatically"),
    "product": ("the operation identity register", _NOTHING),
    "resources": ("resource leases shared by AR's processes, and old copies of that store", _NOTHING),
    "awareness": ("search projections of history and of AR's source (rebuilt from them)", _NOTHING),
    "observability": ("telemetry events", "nothing; it stops taking rows when its 8 segments are full"),
    "canvases": ("canvases", _NOTHING), "connectors": ("connector sign-ins (kept secret)", _NOTHING),
    "controls": ("receipts of control actions", _NOTHING), "hosted-media": ("hosted media job records", _NOTHING),
    "identity": ("the app window's page sessions", _NOTHING),
    "inference-fleet": ("local model team setups", _NOTHING),
    "ingress": ("API clients of other apps (remote access keys)", _NOTHING),
    "jobs": ("records of media, voice and ComfyUI jobs, saved ComfyUI workflows, component setup jobs", _NOTHING),
    "learning": ("learned artifacts and run trajectories", _NOTHING),
    "lifecycle": ("records of the distro and private worker processes", _NOTHING),
    "lm-studio": ("LM Studio connection state", _NOTHING), "settings": ("settings and endpoint routes", _NOTHING),
    "workspaces": ("project copies of conversations and git publication records",
                   "the 'project copy days' setting clears idle copies"),
    "creator": ("ComfyUI private engine state and extensions", _NOTHING),
    "ecosystem": ("imported Agent Skills packages", _NOTHING), "gateway": ("CLI routes and learned route limits",
                                                                          _NOTHING),
    "maintenance": ("maintenance output; no writer in the shipped code", _NOTHING),
    "managed": ("managed runtimes (runtime disk)", _NOTHING),
    "output": ("generated output; no writer in the shipped code", _NOTHING),
    "private-results": ("results of private workers before they are saved as artifacts", _NOTHING),
    "projects": ("video projects", _NOTHING), "qa": ("test output; no writer in the shipped code", _NOTHING),
    "recovery-inbox": ("recovery hand-offs from the guardian", _NOTHING),
    "rootfs-component-reviews": ("reviews of Linux component builds", _NOTHING),
    "rootfs-lifecycle": ("journals of Linux component installs", _NOTHING),
    "backups": ("whole-file copies made by migrations", "nothing; listed below as old copies"),
    "credentials": ("provider keys (encrypted)", _NOTHING), "secrets": ("engine secrets", _NOTHING),
    "application-updates": ("the installed source update receipt and old update bundles", _NOTHING),
    "apps": ("installed Rocko Apps, their private SQLite databases and optional .venv overlays",
             "removing an app from Apps deletes its folder and data; shared components stay"),
    "artifacts": ("saved media, downloaded model files, component packs, saved workflows",
                  "the Media page's storage cleanup, on request only (unreferenced media)"),
    "component-updates": ("staged component downloads and CLI runtimes", "the 'older engine copies' setting"),
    "components": ("installed optional components", _NOTHING),
    "dev-tests": ("test scratch; no writer in the shipped code", _NOTHING),
    "engines": ("engine binaries", _NOTHING), "models": ("model weights (models disk)", _NOTHING),
    "qualification": ("qualification copies of AR's source; no writer in the shipped code", _NOTHING),
    "self-build": ("self-build candidates, sealed builds and their records", _NOTHING),
    "component-pack-views": ("installed component packs (models disk)", _NOTHING),
    "content": ("model content (models disk)", _NOTHING), "workflows": ("expected to stay empty", _NOTHING),
    "cli-jobs": ("CLI agents' job copies of projects, job records and saved patches",
                 "nothing trims the copies; a job's private folders go when it ends"),
    "cli-job-cache": ("git caches of projects for fast job copies (rebuilt when missing)",
                      "the 'project copy days' setting clears idle caches"),
    "own-tools-source": ("a read-only copy of AR's source for own-tools chats",
                         "each new AR process removes the older copies"),
    "outputs": ("music worker output files", _NOTHING),
}
# Top-level names left by old test runs: listed with their size, never read. tests/foundation/test_live_state_fence.py
# only aims at `fence-probe-<32 hex>` paths under the live roots, and asserts the fence refuses the touch. Before the
# fence existed, its open(path, "w"), sqlite3.connect and os.open(O_CREAT) would have left empty files and its rename
# test (os.replace of a 1-byte file "x") a 1-byte file; its os.mkdir aims at /var/log, not the state root. So a real
# leftover is a file of 0 or 1 bytes with no database name (the three on the owner's installation: 0, 0 and 1 byte).
# A folder, or a database-named file, with this name is not what that test made, so the name alone is not trusted:
# see the loop in retention_preview for when the label applies.
LEFTOVERS = (("fence-probe-*", "left by an old run of the live-state fence test (tests/foundation/"
              "test_live_state_fence.py); safe to remove"),)
# Loose files the code writes at the top of the state root, never read here.
LOOSE = {
    "model-storage.json": "which models disk this installation uses",
    "runtime-storage.json": "which runtime disk this installation uses",
    "model-storage-migration.json": "a models disk move in progress",
    "runtime-storage-migration.json": "a runtime disk move in progress",
    "repository-slice.json": "AR's first durable checkpoint",
    "storage-freed-since-shrink.json": "bytes the storage cleanup freed since the disk file was last shrunk",
    "storage-last-run.json": "what the last storage cleanup did: when, who asked, counts, bytes and why any stayed",
    "storage-keeper-last-run.json": "what the automatic storage keeper's last pass did, as storage-last-run.json",
    "storage-folder-sizes.json": "the last measured sizes of the folders the Storage panel only measures",
}
NOT_RECOGNISED = "not recognised: no code of this AR version is known to write it; not opened"
SIZE_ENTRIES = 200_000  # storage1: a not-recognised entry's size is summed over at most this many entries
SIZE_SECONDS = 20.0  # and for at most this long; past either the size is a lower bound.
SIZED = 20  # At most this many entries are sized in one run; the rest are listed without a size.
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


def _linked(entry) -> bool:
    # Junctions are directories to scandir on Windows, even with follow_symlinks=False.
    return entry.is_symlink() or (os.name == "nt" and bool(
        entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT))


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
            read += len(chunk)
            data = tail + chunk
            # Without the preceding byte, a match at the start of this buffer is ambiguous.
            start = int(read > len(data))
            for match in DIGEST.finditer(data, start):
                if chunk and match.end() == len(data):
                    break  # Wait for the following byte or EOF.
                token = match.group().decode()
                if token in known:
                    out.add(token)
            if not chunk:
                break
            tail = data[-65:]  # One digest and its preceding byte.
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
                if _linked(entry):
                    continue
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


def _entry_stat(entry):
    # Windows DirEntry.stat() reports st_dev=0, even for a local folder.
    # Compare like with like and never follow a reparse point for its device.
    return os.lstat(entry.path) if os.name == "nt" else entry.stat(follow_symlinks=False)


def _size(entry, device: int, mounts: set[str], clock, databases: list | None = None) -> tuple[int, bool]:
    """storage1: bytes on disk under one top-level entry, from metadata only: no file is opened, no link followed, no
    other volume entered. At most SIZE_ENTRIES entries and SIZE_SECONDS; then (the sum so far, False). When
    `databases` is a list, the name of every entry inside that looks like a database file is added to it."""
    def used(info) -> int:
        blocks = getattr(info, "st_blocks", None)
        return blocks * 512 if blocks is not None else info.st_size
    try:
        info = entry.stat(follow_symlinks=False)
        if not entry.is_dir(follow_symlinks=False):
            return used(info), True
        total, seen, ends, whole = used(info), 0, clock() + SIZE_SECONDS, True
        pending = [entry.path]
        while pending:
            with os.scandir(pending.pop()) as inside:
                for item in inside:
                    seen += 1
                    if seen > SIZE_ENTRIES or clock() > ends:
                        return total, False
                    if databases is not None and DATABASE.search(item.name):
                        databases.append(item.name)
                    detail = _entry_stat(item)
                    total += used(detail)
                    if (item.is_dir(follow_symlinks=False) and not _linked(item) and detail.st_dev == device
                            and os.path.realpath(item.path) not in mounts):
                        pending.append(item.path)
                    elif item.is_dir(follow_symlinks=False):
                        whole = False  # Another volume inside: its size is not counted.
        return total, whole
    except OSError:
        return 0, False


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
    folders, not_recognised, leftovers, loose_files, sized = [], [], [], [], []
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
        def size_of(entry, names: list | None = None) -> dict:
            # storage1: metadata only, bounded; a cut sum is a lower bound and says so.
            if len(sized) >= SIZED:
                return dict(bytes=None, size_complete=False)
            sized.append(entry.name)
            return dict(zip(("bytes", "size_complete"), _size(entry, root_device, mounts, clock, names)))
        for entry in top:
            budget()
            disposition, reason = FOLDERS.get(entry.name, (None, ""))
            if _linked(entry):
                incomplete.append(f"{'registered folder' if disposition else 'entry'} is a symbolic link: {entry.name}")
                continue
            leftover = next((why for pattern, why in LEFTOVERS if fnmatch.fnmatch(entry.name, pattern)), None)
            if (leftover is not None and disposition is None
                    and not other_volume(entry.path, _entry_stat(entry).st_dev)):
                # A name alone proves nothing. On this volume (a mounted entry takes the path below) the label holds
                # for a regular file whose name is not a database's (never opened, so it can name nothing), and for a
                # real folder whose whole bounded listing shows no database name; a cut or unsized listing cannot say.
                # Anything else, a database-named file included, continues as an unrecognised entry.
                is_dir = entry.is_dir(follow_symlinks=False)
                if is_dir or (entry.is_file(follow_symlinks=False) and not DATABASE.search(entry.name)):
                    database_names: list[str] = []
                    sizing = size_of(entry, database_names)
                    if not is_dir or (sizing["size_complete"] and not database_names):
                        leftovers.append(dict(name=entry.name, what=leftover, **sizing))
                    else:
                        not_recognised.append(dict(name=entry.name, kind="folder", what=NOT_RECOGNISED, **sizing))
                    continue
            if not entry.is_dir(follow_symlinks=False):
                loose += 1
                if entry.name in LOOSE:
                    loose_files.append(dict(name=entry.name, what=LOOSE[entry.name],
                                            bytes=entry.stat(follow_symlinks=False).st_size))
                elif DATABASE.search(entry.name):  # It may name evidence: the count becomes partial.
                    not_recognised.append(dict(name=entry.name, kind="database", what=NOT_RECOGNISED,
                                               **size_of(entry)))
                else:
                    loose_files.append(dict(name=entry.name, what=NOT_RECOGNISED,
                                            bytes=entry.stat(follow_symlinks=False).st_size))
                continue
            volume = other_volume(entry.path, _entry_stat(entry).st_dev)
            if disposition is None:
                if volume:
                    not_recognised.append(dict(name=entry.name, kind="folder", what=f"{NOT_RECOGNISED}; {OTHER_VOLUME}",
                                               bytes=None, size_complete=False))
                else:
                    not_recognised.append(dict(name=entry.name, kind="folder", what=NOT_RECOGNISED, **size_of(entry)))
                continue
            folders.append(dict(name=entry.name, read=HOW_READ[disposition], what=ABOUT[entry.name][0],
                                trims=ABOUT[entry.name][1]))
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
                        not_recognised.append(dict(name=entry.name, kind="folder",
                                                   what="registered as empty but has entries; not opened",
                                                   **size_of(entry)))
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

            def prune_store(path: str) -> bool:
                relative = Path(path).relative_to(state_root)
                # Include retained and pending-disposal branch files even if their mapping
                # has already changed. Never follow a filename supplied by a database.
                if scan and len(relative.parts) > 2 and relative.as_posix() != "harness/branches/v2":
                    return True
                return _excluded(relative.as_posix()) or crossed(path)

            depth = 3 if folder == "harness" else 2 if scan else None
            for item in _files(real[folder], depth=depth, budget=budget,
                               wanted=(lambda name: DATABASE.search(name) is not None) if scan else (lambda name: True),
                               prune=prune_store):
                relative = Path(item.path).relative_to(state_root).as_posix()
                # Copies are never read as references: in scan folders their names never end like a database, and
                # backups/ is not scanned (the copies test keeps a blob named only by a copy an orphan).
                if _excluded(relative) or (relative.startswith("harness/branches/v2/") and crossed(item.path)):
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
        # Totals only from a finished run: a partial count is never shown as a total (its scope says partial).
        orphans=None if not complete else dict(
            scope="partial" if not_read or not_recognised else "every folder", count=len(orphans),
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
                     scan_rule="databases and WALs one and two levels down in scan folders and in "
                               "harness/branches/v2, every file in walk folders"),
        not_read=not_read, loose_files_not_read=loose,
        never_read=never + [dict(folder="harness/native-cli", reason="CLI login homes")],
        # storage1: every folder found, in plain words; what is not recognised (never opened, with its size); leftovers
        # of old test runs; loose files at the top. Listed even when the run did not finish.
        folders=folders, not_recognised=not_recognised, leftovers=leftovers, loose_files=loose_files,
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
                              copies_bytes=(result or {}).get("copies_bytes"),
                              not_recognised=len((result or {}).get("not_recognised", ()))),
                 outcome="succeeded" if error is None else "failed", durable=True)
    except Exception:  # noqa: BLE001 - a report only
        pass
