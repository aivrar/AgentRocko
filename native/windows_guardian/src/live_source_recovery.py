"""Conservatively identify live edits that a pristine recovery image lacks.

Embedded after catalog_overlay.py; imports no installed application code.
Stale receipts are left intact. Unknown or unreadable metadata keeps the full
live-export path, and the caller still verifies any reusable recovery image.
"""
import json
import os
from pathlib import Path
import re
import stat
import sys


def _read_recovery_json(path, maximum):
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError('Linked recovery metadata')
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= maximum:
        raise ValueError('Recovery metadata is not a bounded regular file')
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
                         | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if ((info.st_dev, info.st_ino) != (before.st_dev, before.st_ino)
                or not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= maximum):
            raise ValueError('Recovery metadata exceeds its bound')
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError('Recovery metadata grew beyond its bound')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Recovery metadata is not an object')
    return value


def requires_live_export(build_id, *, state_root=Path('/var/lib/agent-rocko'),
        image_request=Path('/usr/local/share/agent-rocko/rootfs-component-build-request.json'),
        live_catalog=Path('/usr/local/share/agent-rocko/source/config/product/optional-components.json')):
    active = state_root / 'application-updates/active.json'
    overlay = state_root / 'components/catalog-overlay.json'
    pending = state_root / 'application-updates/pending.json'
    def present(path):
        return path.exists() or path.is_symlink()

    if present(pending):
        return True
    if not present(active) and not present(overlay):
        return False
    try:
        if re.fullmatch(r'build-[0-9a-f]{64}', build_id) is None:
            return True
        if present(active):
            receipt = _read_recovery_json(active, 8192)
            if (type(receipt.get('schema')) is not int or receipt['schema'] != 1
                    or re.fullmatch(r'build-[0-9a-f]{64}', str(receipt.get('base_build_id'))) is None
                    or any(re.fullmatch(r'[0-9a-f]{64}', str(receipt.get(key))) is None
                           for key in ('source_revision', 'record_sha256'))
                    or receipt.get('dependency_install_performed') is not False
                    or receipt.get('rootfs_export_performed') is not False):
                return True
            if receipt['base_build_id'] == build_id:
                return True
        if present(overlay):
            receipt = validate_overlay_receipt(_read_recovery_json(overlay, 65536))  # noqa: F821 -- embedded catalog validator
            immutable = _read_recovery_json(image_request, 4 * 1024 * 1024)
            catalog = _read_recovery_json(live_catalog, 4 * 1024 * 1024)
            fingerprint = immutable['component_request']['catalog_fingerprint']
            if (receipt['target_catalog_fingerprint'] != fingerprint
                    or overlay_fingerprint(catalog) != fingerprint):  # noqa: F821 -- embedded catalog validator
                return True
        return False
    except Exception:
        # Any uncertainty keeps the live backup. The native caller additionally
        # requires a unique code AND token, so interpreter/script failures cannot
        # accidentally authorize reuse.
        return True


if __name__ == '__main__':
    if requires_live_export(sys.argv[1]):
        raise SystemExit(0)
    sys.stdout.buffer.write(b'AGENT_ROCKO_LIVE_EXPORT_NOT_REQUIRED\n')
    sys.stdout.buffer.flush()
    raise SystemExit(42)
