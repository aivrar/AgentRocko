"""Metadata-only completeness gate for a freshly imported Linux filesystem.

The guardian verifies the archive before importing. This separate check catches
short extraction even when WSL reports success; it never repairs missing files.
No installed application code or source tree is imported by this program.
"""
from collections import deque
import csv
import io
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tarfile


def archive_tail(archive):
    tail = deque(maxlen=64)
    # WSL exports plain TAR. tarfile also supports older compressed editions.
    with tarfile.open(archive, mode='r:*', stream=True) as stream:
        for member in stream:
            path = PurePosixPath(member.name)
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Unsafe archive member')
            tail.append({'path': str(path), 'type': member.type.decode('ascii'),
                         'size': member.size, 'link': member.linkname})
    if not tail:
        raise ValueError('Empty Linux archive')
    return list(tail)


def check_import(root, tail, *, allow_record_only=False):
    root = Path(root).resolve(strict=True)
    errors = []
    checked = 0

    def mismatch(label):
        errors.append(label)

    if tail is None and allow_record_only:
        tail = []  # User-backup formats may not have representable tail metadata.
    elif not isinstance(tail, list) or not 1 <= len(tail) <= 64:
        raise ValueError('Invalid import-tail evidence')
    for row in tail:
        if not isinstance(row, dict) or set(row) != {'path', 'type', 'size', 'link'}:
            raise ValueError('Invalid import-tail member')
        relative = PurePosixPath(row['path'])
        if relative.is_absolute() or '..' in relative.parts or '\\' in row['path']:
            raise ValueError('Unsafe import-tail path')
        path = root.joinpath(*relative.parts)
        checked += 1
        try:
            info = path.lstat()
            kind = row['type']
            valid = ((kind in ('0', '\0', '7') and stat.S_ISREG(info.st_mode) and info.st_size == row['size'])
                or (kind == '5' and stat.S_ISDIR(info.st_mode))
                or (kind == '2' and stat.S_ISLNK(info.st_mode) and path.readlink().as_posix() == row['link'])
                or (kind == '6' and stat.S_ISFIFO(info.st_mode))
                or (kind == '3' and stat.S_ISCHR(info.st_mode))
                or (kind == '4' and stat.S_ISBLK(info.st_mode)))
            if kind == '1':
                link = PurePosixPath(row['link'])
                if link.is_absolute() or '..' in link.parts:
                    raise ValueError('Unsafe archive hard link')
                other = root.joinpath(*link.parts).stat()
                valid = stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == (other.st_dev, other.st_ino)
            if not valid:
                mismatch(row['path'])
        except OSError:
            mismatch(row['path'])

    prefix = root / 'usr/local'
    records = list((prefix / 'lib/python3.14/site-packages').glob('agent_rocko-*.dist-info/RECORD'))
    if len(records) != 1:
        raise ValueError('Linux import incomplete: application RECORD is missing or ambiguous')
    record = records[0]
    if record.is_symlink() or not 1 <= record.stat().st_size <= 4 * 1024 * 1024:
        raise ValueError('Unsafe application RECORD')
    rows = list(csv.reader(io.StringIO(record.read_text(encoding='utf-8')), strict=True))
    if not 1 <= len(rows) <= 20000:
        raise ValueError('Invalid application RECORD entry count')
    seen = set()
    for row in rows:
        if len(row) != 3:
            raise ValueError('Invalid application RECORD row')
        name, digest, size = row
        relative = PurePosixPath(name)
        path = record.parent.parent.joinpath(*relative.parts)
        target = path.resolve(strict=False)
        if not name or relative.is_absolute() or '\\' in name or not target.is_relative_to(prefix) or target in seen:
            raise ValueError('Unsafe application RECORD path')
        seen.add(target)
        if path.is_symlink() or any(p.is_symlink() for p in path.parents if p.is_relative_to(prefix)):
            raise ValueError('Unsafe application RECORD link')
        if target == record or (not digest and not size and target.suffix == '.pyc'):
            continue
        if not digest.startswith('sha256=') or not size.isdecimal():
            raise ValueError('Invalid application RECORD identity')
        checked += 1
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size != int(size):
                mismatch(name)
        except OSError:
            mismatch(name)
    if record not in seen:
        raise ValueError('Incomplete application RECORD')
    if errors:
        raise ValueError(f'Linux import incomplete ({len(errors)} missing or mismatched): ' + '; '.join(errors[:12]) + '. Retry the installation.')
    return {'checked_files': checked, 'tail_members': len(tail)}
