"""Initialize only a newly attached, empty VHD identified against a prior inventory."""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess

spec = importlib.util.spec_from_file_location('model_volume', Path(__file__).with_name('model_volume.py'))
volume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(volume)


def inventory(run=subprocess.run):
    result = run(['lsblk', '--json', '--bytes', '--output', 'PATH,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MAJ:MIN'],
                 check=True, capture_output=True, text=True, timeout=20)
    return json.loads(result.stdout)['blockdevices']


def new_empty_disk(before, after, size):
    old = {row['path']: row for row in before}
    current = {row['path']: row for row in after}
    volume.require(all(current.get(path) == row for path, row in old.items()),
                   'Block-device inventory changed; refusing format')
    added = [row for path, row in current.items() if path not in old]
    volume.require(len(added) == 1, 'Expected exactly one newly attached disk')
    disk = added[0]
    volume.require(disk['size'] == size and disk['type'] == 'disk' and not disk.get('fstype')
                   and not any(disk.get('mountpoints') or []) and not disk.get('children')
                   and re.fullmatch(r'/dev/sd[a-z]+', disk['path']),
                   'New disk is not the exact empty VHD; refusing format')
    return disk['path']


def initialize(before, size, config, run=subprocess.run, *, storage=volume):
    storage.validate(config)
    storage.require(os.geteuid() == 0, 'Volume initialization requires root')
    device = new_empty_disk(before, inventory(run), size)
    probe = run(['blkid', '-p', device], capture_output=True, text=True, timeout=15)
    volume.require(probe.returncode == 2 and not probe.stdout.strip(), 'Disk contains a filesystem/signature')
    # Do not use -F: mkfs must also refuse an unsafe target itself.
    # Newly created dynamic VHDs already return zeros. Discarding their entire
    # logical capacity can stall the WSL storage path for minutes on USB media.
    # Group filesystem metadata to avoid allocating a VHD block for every small
    # bitmap (Microsoft's ext4/dynamic-VHDX guidance recommends -G 4096).
    run(['mkfs.ext4', '-q', '-m', '0', '-i', '1048576', '-G', '4096', '-J', 'size=32',
         '-E', 'nodiscard,lazy_itable_init=1,lazy_journal_init=1',
         '-U', config['filesystem_uuid'], '-L', 'ar-models' if storage is volume else 'ar-runtimes', device],
        check=True, timeout=120)
    root = storage.plain(storage.mount_root(config))
    root.mkdir(parents=True, exist_ok=True)
    storage.require(not any(root.iterdir()) and not os.path.ismount(root), 'Volume mount location is occupied')
    run(['mount', '-t', 'ext4', device, str(root)], check=True, timeout=20)
    try:
        for key in config['roots']:
            (root / key).mkdir()
        storage.write_config(config, root / getattr(storage, 'MARKER', '.agent-rocko-models.json'))
        storage.verify_volume(config, root, run=run)
    except BaseException:
        try:
            run(['umount', str(root)], check=False, timeout=20)
        except Exception:
            pass
        raise
    return {'initialized': True, 'volume_id': config['volume_id'], 'filesystem_uuid': config['filesystem_uuid']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inventory', 'initialize'))
    parser.add_argument('--kind', choices=('model', 'runtime'), default='model')
    parser.add_argument('--roots')
    parser.add_argument('--before-base64')
    parser.add_argument('--bytes', type=int)
    parser.add_argument('--volume-id')
    parser.add_argument('--filesystem-uuid')
    args = parser.parse_args()
    if args.action == 'inventory':
        result = inventory()
    else:
        volume.require(args.bytes is not None and 256 * 1024**2 <= args.bytes <= 16 * 1024**4,
                       'Unsupported model-volume capacity')
        before = json.loads(base64.b64decode(args.before_base64, validate=True))
        storage = volume
        if args.kind == 'runtime':
            from agent_rocko import runtime_storage
            storage = runtime_storage
        config = {'schema': 1, 'volume_id': args.volume_id, 'filesystem_uuid': args.filesystem_uuid,
            'roots': args.roots.split(',') if args.roots is not None else sorted(storage.TARGETS)}
        if args.kind == 'runtime':
            config['kind'] = 'runtimes'
        result = initialize(before, args.bytes, config, storage=storage)
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
