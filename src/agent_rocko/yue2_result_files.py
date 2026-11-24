"""Owned YuE2 WAV handoff: small IPC receipts, streamed artifact publication.

Only trusted service configuration supplies the root. No worker-provided path
is accepted. Completed files survive worker unload until the operation commits.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat

_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}\Z')
# A transport/disk safety ceiling, not a song-duration control. The model's
# context and admitted memory govern generation; no base64 response limit does.
MAX_WAV_BYTES = 256 * 1024 * 1024


def result_path(root, worker_id, job_id, *, create=False):
    if not all(isinstance(value, str) and _ID.fullmatch(value) for value in (worker_id, job_id)):
        raise ValueError('YuE2 result identity is invalid')
    root = Path(root).absolute()
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink() or root.resolve() != root:
        raise ValueError('YuE2 result storage is redirected')
    _private_directory(root)
    folder = root / hashlib.sha256(worker_id.encode()).hexdigest()
    if create:
        folder.mkdir(exist_ok=True, mode=0o700)
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError('YuE2 worker result storage is redirected')
    if folder.exists():
        _private_directory(folder)
    return folder / (hashlib.sha256(job_id.encode()).hexdigest() + '.wav')


def receipt(path):
    """Hash a completed regular file without materializing the WAV in JSON."""
    path = Path(path)
    digest = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)), 'rb') as stream:
        mode = os.fstat(stream.fileno())
        if (not stat.S_ISREG(mode.st_mode) or not 44 < mode.st_size <= MAX_WAV_BYTES
                or path.is_symlink() or (os.name == 'posix' and mode.st_uid != os.geteuid())):
            raise ValueError('YuE2 output file is invalid or exceeds its disk limit')
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return {'size_bytes': mode.st_size, 'sha256': digest.hexdigest()}


def verified_file(root, worker_id, job_id, value):
    if not isinstance(value, dict) or set(value) != {'size_bytes', 'sha256'}:
        raise ValueError('YuE2 output receipt is invalid')
    if (type(value['size_bytes']) is not int or not 44 < value['size_bytes'] <= MAX_WAV_BYTES
            or not isinstance(value['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', value['sha256'])):
        raise ValueError('YuE2 output receipt exceeds its bounds')
    path = result_path(root, worker_id, job_id)
    if receipt(path) != value:
        raise ValueError('YuE2 completed output failed integrity verification')
    return path


def discard(root, worker_id, job_id):
    path = result_path(root, worker_id, job_id)
    for entry in (path, path.with_suffix('.partial'), path.with_suffix('.result.json'), path.with_suffix('.result.partial')):
        if entry.exists() or entry.is_symlink():
            if not stat.S_ISREG(entry.lstat().st_mode):
                raise ValueError('YuE2 completed output is redirected')
            entry.unlink()


def open_partial(path):
    path = Path(path)
    if path.exists():
        raise FileExistsError('Completed YuE2 output already exists; recover it instead of regenerating')
    discard_partial_file(path.with_suffix('.partial'))
    return os.fdopen(os.open(path.with_suffix('.partial'),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600), 'wb')


def discard_partial_file(path):
    path = Path(path)
    if path.suffix != '.partial' or path.parent.resolve() != path.parent.absolute():
        raise ValueError('Invalid YuE2 partial output path')
    _private_directory(path.parent)
    if path.exists() or path.is_symlink():
        status = path.lstat()
        if not stat.S_ISREG(status.st_mode) or (os.name == 'posix' and status.st_uid != os.geteuid()):
            raise ValueError('YuE2 partial output is not an owned regular file')
        path.unlink()


def discard_partials(root, worker_id, job_id):
    path = result_path(root, worker_id, job_id)
    discard_partial_file(path.with_suffix('.partial'))
    discard_partial_file(path.with_suffix('.result.partial'))


def _private_directory(path):
    if not path.exists():
        return
    status = path.stat()
    if not stat.S_ISDIR(status.st_mode) or (os.name == 'posix' and
            (status.st_uid != os.geteuid() or status.st_mode & 0o077)):
        raise ValueError('YuE2 output directory must be private and owned by this runtime')


def sync_directory(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_result(root, worker_id, job_id, result):
    path = result_path(root, worker_id, job_id, create=True)
    raw = json.dumps({'worker_id': worker_id, 'job_id': job_id, 'result': result},
                     ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(raw) > 512 * 1024:
        raise ValueError('YuE2 saved result metadata exceeds its bound')
    partial = path.with_suffix('.result.partial')
    discard_partial_file(partial)
    with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                          getattr(os, 'O_NOFOLLOW', 0), 0o600), 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, path.with_suffix('.result.json'))
    sync_directory(path.parent)


def recover_result(root, worker_id, job_id):
    path = result_path(root, worker_id, job_id).with_suffix('.result.json')
    if not path.exists():
        audio = path.with_suffix('').with_suffix('.wav')
        if audio.exists():
            # The final WAV rename is an effect even if metadata IPC was lost.
            # Preserve useful audio without claiming the score/song completed.
            return {'audio_file_receipt': receipt(audio), 'completion_state': 'unknown',
                    'warnings': ['Recovered saved audio; its score and completion metadata were unavailable']}
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)), 'rb') as stream:
        status = os.fstat(stream.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_size > 512 * 1024:
            raise ValueError('YuE2 saved result metadata exceeds its bound')
        value = json.loads(stream.read(512 * 1024 + 1))
    if (not isinstance(value, dict) or set(value) != {'worker_id', 'job_id', 'result'}
            or value['worker_id'] != worker_id or value['job_id'] != job_id
            or not isinstance(value['result'], dict)):
        raise ValueError('YuE2 saved result identity differs')
    result = value['result']
    if 'audio_file_receipt' in result:
        verified_file(root, worker_id, job_id, result['audio_file_receipt'])
    return result
