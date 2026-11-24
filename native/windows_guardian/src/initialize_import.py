"""Validate extraction before assigning a fresh image its verified identity."""
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


def initialize(root, build_id, tail):
    if build_id and re.fullmatch(r'build-[0-9a-f]{64}', build_id) is None:
        raise ValueError('Invalid verified image identity')
    root = Path(root)
    loader = root / 'usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    directory = root / 'usr/lib64'
    target = directory / 'ld-linux-x86-64.so.2'
    expected = '../lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    if loader.is_symlink() or not loader.is_file() or directory.is_symlink() or not directory.is_dir():
        raise ValueError('Linux import incomplete: unsafe system loader layout')
    with loader.open('rb') as stream:
        if stream.read(4) != b'\x7fELF':
            raise ValueError('Linux import incomplete: system loader is not ELF')
    if not target.is_symlink() or os.readlink(target) != expected:
        raise ValueError('Linux import incomplete: system loader link is missing or changed; retry installation')
    result = check_import(root, tail, allow_record_only=not build_id)
    if not build_id:
        return result  # Recovery must preserve the restored build marker.
    if os.name == 'posix':
        source = root / 'usr/local/share/agent-rocko/source'
        if source.is_symlink():
            raise ValueError('Imported source must be a plain directory')
        for directory_path, directories, files in os.walk(source, followlinks=False):
            for path in [Path(directory_path), *(Path(directory_path) / n for n in directories + files)]:
                if not path.is_symlink():
                    os.chmod(path, stat.S_IMODE(path.stat().st_mode) & ~0o022)
    marker = root / 'etc/agent-rocko-build-id'
    if any(parent.is_symlink() for parent in (marker.parent, root / 'usr', directory.parent)):
        raise ValueError('Imported initialization path is unsafe')
    payload = (build_id + '\n').encode('ascii')
    if marker.exists() or marker.is_symlink():
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != len(payload) or marker.read_bytes() != payload:
            raise ValueError('Imported identity is unsafe or belongs to another image')
    else:
        descriptor, name = tempfile.mkstemp(prefix='.agent-rocko-first-import.', dir=marker.parent)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o644)
            os.link(temporary, marker)
        finally:
            temporary.unlink(missing_ok=True)
    if os.name == 'posix':
        handle = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    return result


if __name__ == '__main__':
    build_id, expected_sha = sys.argv[1:]
    # WSL's Windows command bridge refuses an empty argument.
    if build_id == '-':
        build_id = ''
    # The verified bytes arrive directly from Windows, even on first boot or
    # when the portable drive is not automatically mounted inside Linux.
    raw = sys.stdin.buffer.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024 or hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError('Import evidence differs from the verified envelope')
    evidence = json.loads(raw)
    if build_id and 'build-' + evidence['rootfs_sha256'].lower() != build_id:
        raise ValueError('Import evidence belongs to another image')
    print(json.dumps(initialize(Path('/'), build_id, evidence['import_tail'])), flush=True)
