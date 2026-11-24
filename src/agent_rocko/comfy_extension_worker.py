"""Owned source-acquisition process; it never imports the acquired extension."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError

from .bounded_json import read_bounded_json
from .comfy_extension_acquisition import acquire_source
from .comfy_extensions import ComfyExtensionError, _real
from .component_transaction import _fsync_directory


def write_record(root, name, value):
    temporary = root / (name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, allow_nan=False, separators=(',', ':'))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, root / name)
    _fsync_directory(root)


def execute(root, request, *, acquire=acquire_source):
    _real(root)
    deadline = time.monotonic() + 180
    last = [0.0, None]

    def check():
        if time.monotonic() >= deadline:
            raise TimeoutError('Extension acquisition deadline exceeded')

    def progress(**value):
        now = time.monotonic()
        if value['phase'] != last[1] or now - last[0] >= 0.5:
            write_record(root, 'progress.json', {'operation_id': request['operation_id'], **value})
            last[:] = [now, value['phase']]

    result = acquire(request['repository'], request['ref'], root, extras=request['extras'],
                     check_active=check, progress=progress)
    check()
    write_record(root, 'result.json', {'schema_version': 1, 'operation_id': request['operation_id'], **result})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-root', required=True, type=Path)
    root = parser.parse_args().job_root.absolute()
    _real(root)
    request = read_bounded_json(root/'request.json', max_bytes=16384)
    try:
        execute(root, request)
    except Exception as error:
        message = (str(error) if isinstance(error, (ComfyExtensionError, TimeoutError))
                   else f'GitHub returned HTTP {error.code}' if isinstance(error, HTTPError)
                   else f'Source preparation failed ({type(error).__name__})')
        write_record(root, 'failure.json', {'operation_id': request['operation_id'], 'message': message[:1024]})
        raise


if __name__ == '__main__':
    main()
