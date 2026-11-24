"""Non-executing, bounded acquisition of a pinned public extension source.

Run under the existing owned-process runner. A prepared source tree is only a
review candidate: it is not placed in any Comfy custom-node search path here.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import time
from urllib.parse import quote, urlsplit
import zipfile

from .comfy_extension_catalog import _repository
from .comfy_extension_dependencies import inspect_dependencies
from .comfy_extensions import ComfyExtensionError, _real
from .model_hub_download_worker import _open

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_TREE_BYTES = 256 * 1024 * 1024
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_METADATA_BYTES = 2 * 1024 * 1024


def _parts(name):
    if not isinstance(name, str) or len(name) > 1024 or '\\' in name or '\x00' in name:
        raise ComfyExtensionError('Extension archive contains an unsafe path')
    pieces = name.removesuffix('/').split('/')
    if not 1 <= len(pieces) <= 24 or any(
        part in {'', '.', '..'} or len(part) > 200 or part.endswith((' ', '.'))
        or any(ord(char) < 32 or char in ':<>|?*"' for char in part)
        or part.split('.')[0].casefold() in {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}
        for part in pieces
    ):
        raise ComfyExtensionError('Extension archive contains an unsafe portable path')
    return tuple(pieces)


def extract_archive(archive_path, destination, *, check_active=lambda: None, progress=lambda **_: None):
    """Extract regular files only into one absent, owned staging directory."""
    archive_path, destination = Path(archive_path).absolute(), Path(destination).absolute()
    info = _real(archive_path)
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ARCHIVE_BYTES:
        raise ComfyExtensionError('Extension archive exceeds its compressed byte limit')
    _real(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise ComfyExtensionError('Extension staging directory already exists')
    created = False
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= MAX_ENTRIES:
                raise ComfyExtensionError('Extension archive exceeds its entry limit')
            total, paths, aliases, prefix = 0, {}, {}, None
            for member in members:
                check_active()
                if member.orig_filename != member.filename:
                    raise ComfyExtensionError('Extension archive contains a truncated path')
                parts = _parts(member.filename)
                if prefix is None:
                    prefix = parts[0]
                if parts[0] != prefix:
                    raise ComfyExtensionError('Extension archive must have one repository root')
                mode = (member.external_attr >> 16) & 0xFFFF
                if member.flag_bits & 1 or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ComfyExtensionError('Extension archives cannot contain links, special or encrypted files')
                if (stat.S_ISDIR(mode) and not member.is_dir()) or (stat.S_ISREG(mode) and member.is_dir()):
                    raise ComfyExtensionError('Extension archive file type disagrees with its path')
                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ComfyExtensionError('Extension archive compression is unsupported')
                if len(parts) == 1:
                    if not member.is_dir():
                        raise ComfyExtensionError('Extension archive root must be a directory')
                    continue
                relative = '/'.join(parts[1:])
                if relative in paths:
                    raise ComfyExtensionError('Extension archive repeats a path')
                # Include implicit parents in case-collision checks, even when
                # a ZIP omits directory entries.
                for length in range(1, len(parts)):
                    alias = '/'.join(parts[1:length+1])
                    old = aliases.setdefault(alias.casefold(), alias)
                    if old != alias:
                        raise ComfyExtensionError('Extension archive paths collide across platforms')
                    if len(aliases) >= MAX_ENTRIES:
                        raise ComfyExtensionError('Extension archive exceeds its expanded entry limit')
                if member.file_size < 0 or member.file_size > MAX_FILE_BYTES:
                    raise ComfyExtensionError('Extension archive file exceeds its byte limit')
                total += member.file_size
                if total > MAX_TREE_BYTES:
                    raise ComfyExtensionError('Extension archive exceeds its expanded byte limit')
                paths[relative] = member
            for name, member in paths.items():
                if member.is_dir() and member.file_size:
                    raise ComfyExtensionError('Extension archive directory contains file data')
                for parent in PurePosixPath(name).parents:
                    old = paths.get(parent.as_posix())
                    if old is not None and not old.is_dir():
                        raise ComfyExtensionError('Extension archive file conflicts with a directory')
            if '__init__.py' not in paths or paths['__init__.py'].is_dir():
                raise ComfyExtensionError('Extension package must include its root __init__.py')
            if shutil.disk_usage(destination.parent).free < total + 256 * 1024**2:
                raise ComfyExtensionError('Insufficient temporary disk space for extension source')
            destination.mkdir(mode=0o700)
            created = True
            manifest = []
            written = 0
            for name, member in sorted(paths.items()):
                check_active()
                target = destination.joinpath(*PurePosixPath(name).parts)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                digest, size = hashlib.sha256(), 0
                with archive.open(member) as source, target.open('xb') as output:
                    while chunk := source.read(256 * 1024):
                        check_active()
                        size += len(chunk)
                        if size > member.file_size or size > MAX_FILE_BYTES:
                            raise ComfyExtensionError('Extension archive file exceeds its declared size')
                        output.write(chunk)
                        digest.update(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if size != member.file_size:
                    raise ComfyExtensionError('Extension archive file is incomplete')
                # Preserve only ordinary executable permission, not setuid or
                # ownership attributes from the archive.
                os.chmod(target, 0o755 if (member.external_attr >> 16) & 0o111 else 0o644)
                written += size
                manifest.append({'path': name, 'size_bytes': size, 'sha256': digest.hexdigest()})
                progress(phase='extracting', bytes_done=written, total_bytes=total)
            return {'files': manifest, 'total_bytes': written,
                'tree_sha256': hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()}
    except BaseException:
        if created:
            # This exact directory was absent before this operation. Never
            # remove a pre-existing directory or follow a replaced staging root.
            if destination.is_symlink() or destination.resolve().parent != destination.parent.resolve():
                raise ComfyExtensionError('Extension staging identity changed; cleanup requires review') from None
            shutil.rmtree(destination)
        raise


def _read_response(url, maximum, *, check_active, opener):
    response, final_url = opener(url, offset=0, accept='application/vnd.github+json')
    try:
        if urlsplit(final_url).hostname not in {'api.github.com', 'codeload.github.com'}:
            raise ComfyExtensionError('Extension source redirected outside GitHub acquisition hosts')
        chunks, size = [], 0
        while True:
            check_active()
            chunk = response.read(min(64 * 1024, maximum + 1 - size))
            if not chunk:
                return b''.join(chunks)
            size += len(chunk)
            if size > maximum:
                raise ComfyExtensionError('Extension metadata exceeded its byte limit')
            chunks.append(chunk)
    finally:
        response.close()


def acquire_source(repository, ref, job_root, *, extras=(), check_active=lambda: None,
                   progress=lambda **_: None, opener=_open):
    """Prepare one exact source revision and report dependencies; never install."""
    canonical = _repository(repository)
    if canonical is None:
        raise ComfyExtensionError('Choose a public GitHub repository')
    if ref is not None and (not isinstance(ref, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,127}', ref) is None or any(part in {'', '.', '..'} for part in ref.split('/'))):
        raise ComfyExtensionError('Extension revision selector is invalid')
    job_root = Path(job_root).absolute()
    if not stat.S_ISDIR(_real(job_root).st_mode):
        raise ComfyExtensionError('Extension job storage is unavailable')
    archive_path, destination = job_root/'source.zip', job_root/'source'
    if archive_path.exists() or archive_path.is_symlink() or destination.exists() or destination.is_symlink():
        raise ComfyExtensionError('This acquisition already has files; inspect or recover it before retrying')
    if shutil.disk_usage(job_root).free < MAX_ARCHIVE_BYTES + MAX_TREE_BYTES + 256 * 1024**2:
        raise ComfyExtensionError('Insufficient temporary disk space for extension acquisition')
    check_active()
    slug = canonical.removeprefix('https://github.com/')
    commit = ref if ref and re.fullmatch('[0-9a-fA-F]{40}', ref) else None
    if commit is None:
        progress(phase='resolving', bytes_done=0, total_bytes=None)
        url = f'https://api.github.com/repos/{slug}/commits'
        url += '/' + quote(ref, safe='') if ref else '?per_page=1'
        try:
            reply = json.loads(_read_response(url, MAX_METADATA_BYTES, check_active=check_active, opener=opener))
            commit = reply[0]['sha'] if ref is None else reply['sha']
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ComfyExtensionError('GitHub returned invalid revision metadata') from exc
    if not isinstance(commit, str) or re.fullmatch('[0-9a-fA-F]{40}', commit) is None:
        raise ComfyExtensionError('Extension revision did not resolve to an exact commit')
    commit = commit.lower()
    url = f'https://codeload.github.com/{slug}/zip/{commit}'
    response, final_url = opener(url, offset=0)
    size, digest = 0, hashlib.sha256()
    opened = False
    try:
        if urlsplit(final_url).hostname != 'codeload.github.com':
            raise ComfyExtensionError('Extension archive redirected outside its source host')
        length = response.headers.get('Content-Length')
        total = int(length) if length and length.isdecimal() else None
        if total is not None and not 0 < total <= MAX_ARCHIVE_BYTES:
            raise ComfyExtensionError('Extension archive exceeds its compressed byte limit')
        with archive_path.open('xb') as output:
            opened = True
            while True:
                check_active()
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise ComfyExtensionError('Extension archive exceeds its compressed byte limit')
                output.write(chunk)
                digest.update(chunk)
                progress(phase='downloading', bytes_done=size, total_bytes=total)
            output.flush()
            os.fsync(output.fileno())
        if not size or total is not None and size != total:
            raise ComfyExtensionError('Extension archive download is incomplete')
    except BaseException:
        if opened:
            archive_path.unlink(missing_ok=True)
        raise
    finally:
        response.close()
    try:
        tree = extract_archive(archive_path, destination, check_active=check_active, progress=progress)
        progress(phase='checking_requirements', bytes_done=size, total_bytes=size)
        dependencies = inspect_dependencies(destination, extras=extras, check_active=check_active)
        result = {'repository': canonical, 'requested_ref': ref, 'commit': commit,
                  'archive_sha256': digest.hexdigest(), 'archive_bytes': size,
                  **tree, 'dependencies': dependencies, 'prepared_at_ns': time.time_ns(),
                  'installed': False, 'executes_extension_code': False}
        return result
    finally:
        # Extracted source and reports are the review candidate. The redundant
        # compressed copy has no recovery role after extraction is attempted.
        archive_path.unlink(missing_ok=True)
