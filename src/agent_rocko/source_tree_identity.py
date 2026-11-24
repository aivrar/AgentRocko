"""Dependency-free byte identities shared with the stopped source updater.

The algorithm and bounds are the existing rootfs dependency identity contract.
No installed product, optional library, model or native component is imported.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import stat
from typing import Any


MAX_COMPONENT_INPUTS = 64
MAX_NATIVE_INPUTS = 64
MAX_OUTPUT_IDENTITIES = 128
MAX_SOURCE_CHARS = 4096
MAX_TREE_ENTRIES = 8192
MAX_TREE_FILES = 4096
MAX_TREE_DEPTH = 32
MAX_SOURCE_FILE_BYTES = 8 * 1024 * 1024
MAX_TREE_BYTES = 64 * 1024 * 1024
MAX_LOCK_BYTES = 512 * 1024
MAX_TEXT_CHARS = 2048
MAX_EXECUTABLE_BYTES = 1024 * 1024 * 1024


def _text(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ):
        raise ValueError('invalid bounded text')
    return value


def _source(value: Any) -> str:
    value = _text(value, MAX_SOURCE_CHARS)
    if '\\' in value or ':' in value or any(part in {'', '.', '..'} for part in value.split('/')):
        raise ValueError('source must be a literal relative POSIX path')
    return value


def _stat(path: Path) -> os.stat_result:
    observed = path.lstat()
    if stat.S_ISLNK(observed.st_mode) or getattr(observed, 'st_file_attributes', 0) & 0x400:
        raise ValueError('links and reparse points are not allowed')
    if not (stat.S_ISDIR(observed.st_mode) or stat.S_ISREG(observed.st_mode)):
        raise ValueError('only regular files and directories are allowed')
    return observed


def _chain(path: Path) -> os.stat_result:
    for parent in reversed(path.parents):
        if not stat.S_ISDIR(_stat(parent).st_mode):
            raise ValueError('path ancestor is not a directory')
    return _stat(path)


def _identity(observed: os.stat_result) -> tuple[int, ...]:
    return (
        observed.st_dev, observed.st_ino, observed.st_mode,
        observed.st_size, observed.st_mtime_ns, observed.st_ctime_ns,
    )


def _read(path: Path, limit: int) -> bytes:
    before = _chain(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('lock or source file must be regular')
    if before.st_size > limit:
        raise ValueError('file exceeds byte bound')
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        # Windows can report different ctime values through lstat and fstat.
        # Compare common metadata across APIs, retaining full same-API checks.
        if _identity(opened)[:-1] != _identity(before)[:-1]:
            raise ValueError('file changed before read')
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if len(data) > limit:
        raise ValueError('file exceeds byte bound')
    if (
        len(data) != before.st_size
        or _identity(after) != _identity(opened)
        or _identity(_chain(path)) != _identity(before)
    ):
        raise ValueError('file changed during read')
    return data


def _tree_digest(directory: Path) -> str:
    records: list[dict[str, Any]] = []
    snapshots: list[tuple[Path, tuple[int, ...]]] = []
    entry_count = 0
    total_bytes = 0

    def walk(current: Path, depth: int) -> None:
        nonlocal entry_count, total_bytes
        if depth > MAX_TREE_DEPTH:
            raise ValueError('tree exceeds depth bound')
        before = _chain(current)
        if not stat.S_ISDIR(before.st_mode):
            raise ValueError('bundled source must be a directory')
        snapshots.append((current, _identity(before)))
        children: list[Path] = []
        with os.scandir(current) as iterator:
            for child in iterator:
                entry_count += 1
                if entry_count > MAX_TREE_ENTRIES:
                    raise ValueError('tree exceeds entry bound')
                children.append(current / child.name)
        for child in sorted(children, key=lambda item: item.name):
            observed = _chain(child)
            relative = _source(child.relative_to(directory).as_posix())
            # Inspect links and special files even when their names are excluded.
            if stat.S_ISDIR(observed.st_mode):
                if child.name != '__pycache__':
                    walk(child, depth + 1)
                continue
            if child.suffix in {'.pyc', '.pyo'}:
                continue
            if len(records) >= MAX_TREE_FILES:
                raise ValueError('tree exceeds file bound')
            if total_bytes + observed.st_size > MAX_TREE_BYTES:
                raise ValueError('tree exceeds total byte bound')
            data = _read(child, MAX_SOURCE_FILE_BYTES)
            if _identity(_chain(child)) != _identity(observed):
                raise ValueError('source changed during traversal')
            total_bytes += len(data)
            if total_bytes > MAX_TREE_BYTES:
                raise ValueError('tree exceeds total byte bound')
            snapshots.append((child, _identity(observed)))
            records.append({
                'path': relative,
                'size_bytes': len(data),
                'sha256': hashlib.sha256(data).hexdigest(),
            })
        if _identity(_chain(current)) != _identity(before):
            raise ValueError('directory changed during traversal')

    walk(directory, 0)
    if not records:
        raise ValueError('bundled source tree is empty')
    for path, expected in snapshots:
        if _identity(_chain(path)) != expected:
            raise ValueError('source tree changed during collection')
    return source_tree_records_digest(records)


def source_tree_records_digest(records):
    """The same canonical file inventory, including projected source updates."""
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_TREE_FILES:
        raise ValueError('tree exceeds file bound or is empty')
    seen, directories, total = set(), set(), 0
    for row in records:
        if not isinstance(row, dict) or set(row) != {'path', 'size_bytes', 'sha256'}:
            raise ValueError('invalid source file inventory')
        name = _source(row['path'])
        parts = name.split('/')
        if name in seen or len(parts) > MAX_TREE_DEPTH + 1:
            raise ValueError('duplicate or deep source file')
        seen.add(name)
        directories.update('/'.join(parts[:index]) for index in range(1, len(parts)))
        size = row['size_bytes']
        if type(size) is not int or not 0 <= size <= MAX_SOURCE_FILE_BYTES:
            raise ValueError('file exceeds byte bound')
        if not isinstance(row['sha256'], str) or re.fullmatch('[0-9a-f]{64}', row['sha256']) is None:
            raise ValueError('invalid source file checksum')
        total += size
    if total > MAX_TREE_BYTES or len(seen) + len(directories) > MAX_TREE_ENTRIES:
        raise ValueError('tree exceeds total byte or entry bound')
    records = sorted(records, key=lambda row: row['path'])
    canonical = json.dumps(
        records, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False,
    ).encode('utf-8')
    return hashlib.sha256(canonical).hexdigest()

