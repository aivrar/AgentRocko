"""Verify/bind AR's external ext4 model volume without Windows model-file I/O.

The Windows launcher attaches the VHD. This helper never formats a device,
downloads a model, follows a missing mount, or removes existing model data.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

TARGETS = {
    'models': '/var/lib/agent-rocko/models',
    'content': '/var/lib/agent-rocko/content',
    'huggingface': '/var/cache/agent-rocko/inference/vllm/huggingface',
    'downloads': '/var/cache/agent-rocko/component-packs',
    'views': '/var/lib/agent-rocko/component-pack-views',
}
CONFIG = Path('/var/lib/agent-rocko/model-storage.json')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plain(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        require(not part.is_symlink(), f'Model-volume root traverses a symlink: {part}')
    return path


def read(path):
    path = plain(path)
    require(path.is_file() and path.stat().st_size <= 16384, 'Missing/oversized model-volume metadata')
    return json.loads(path.read_bytes())


def validate(value):
    require(isinstance(value, dict) and set(value) == {'schema', 'volume_id', 'filesystem_uuid', 'roots'},
            'Invalid model-volume configuration')
    require(type(value['schema']) is int and value['schema'] == 1 and re.fullmatch('[0-9a-f]{32}', value['volume_id']), 'Invalid volume identity')
    require(re.fullmatch('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', value['filesystem_uuid']),
            'Invalid filesystem identity')
    roots = value['roots']
    require(isinstance(roots, list) and roots and len(roots) <= len(TARGETS)
            and all(isinstance(key, str) and key in TARGETS for key in roots)
            and len(set(roots)) == len(roots), 'Invalid model roots')
    return value


def mount_root(config):
    return Path('/mnt/wsl') / ('agent-rocko-models-' + config['volume_id'])


def _raise_walk_error(error):
    raise error


def empty_stores(targets=TARGETS):
    for value in targets.values():
        path = plain(value)
        require(not os.path.ismount(path), 'Existing model store is mounted')
        if path.exists():
            require(path.is_dir(), 'Model store is not a directory')
            for directory, directories, files in os.walk(path, onerror=_raise_walk_error):
                require(Path(directory).stat().st_dev == path.stat().st_dev, 'Nested model mount requires explicit migration')
                require(not files and not any((Path(directory) / name).is_symlink() for name in directories),
                        'Model migration required before external storage activation')
    return {'model_stores_empty': True}


def find_mount(path, run=subprocess.run):
    result = run(['findmnt', '--json', '--target', str(path), '--output', 'TARGET,FSTYPE,UUID'],
                 capture_output=True, text=True, timeout=15, check=False)
    require(result.returncode == 0, f'Cannot inspect model mount: {path}')
    rows = json.loads(result.stdout).get('filesystems', [])
    require(len(rows) == 1, 'Ambiguous model mount')
    return rows[0]


def verify_volume(config, root=None, run=subprocess.run):
    validate(config)
    root = plain(root or mount_root(config))
    require(root.is_dir() and os.path.ismount(root), 'Model volume is not mounted; attach its portable VHD first')
    observed = find_mount(root, run)
    require(observed.get('target') == str(root) and observed.get('fstype') == 'ext4'
            and observed.get('uuid') == config['filesystem_uuid'], 'Mounted model filesystem identity differs')
    require(validate(read(root / '.agent-rocko-models.json')) == config, 'Model volume belongs to another configuration')
    for key in config['roots']:
        source = plain(root / key)
        require(source.is_dir() and source.stat().st_dev == root.stat().st_dev, 'Model directory is absent or on another filesystem')
    return root


def verify_bindings(config, root=None, targets=TARGETS, run=subprocess.run):
    root = verify_volume(config, root, run)
    for key in config['roots']:
        target = plain(targets[key])
        require(target.is_dir() and os.path.ismount(target), f'Model bind mount missing: {target}')
        source_stat, target_stat = (root / key).stat(), target.stat()
        require((source_stat.st_dev, source_stat.st_ino) == (target_stat.st_dev, target_stat.st_ino),
                f'Model bind mount points elsewhere: {target}')
    return {'model_volume_verified': True, 'volume_id': config['volume_id'], 'roots': config['roots']}


def bind(config, root=None, targets=TARGETS, run=subprocess.run):
    root = verify_volume(config, root, run)
    # Preflight every target before the first mount. Existing content must first
    # be migrated explicitly; never hide it beneath a fresh volume.
    pending = []
    for key in config['roots']:
        target = plain(targets[key])
        if os.path.ismount(target):
            before, after = (root / key).stat(), target.stat()
            require((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino), 'Existing model mount differs')
            continue
        empty_stores({key: target})
        pending.append((root / key, target))
    for source, target in pending:
        target.mkdir(parents=True, exist_ok=True)
        run(['mount', '--bind', str(source), str(target)], check=True, timeout=15)
    return verify_bindings(config, root, targets, run)


def write_config(config, path=CONFIG):
    validate(config)
    path = plain(path)
    if path.exists():
        require(read(path) == config, 'Installed model-volume configuration differs')
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.model-volume-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(config, stream, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == 'posix':
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def unbind(config, targets=TARGETS, run=subprocess.run):
    root = verify_volume(config, run=run)
    import fcntl
    lock = Path('/run/agent-rocko/supervisor.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    with plain(lock).open('a+b') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Stop AR before detaching model storage') from error
        for key in reversed(config['roots']):
            target = plain(targets[key])
            if os.path.ismount(target):
                before, after = (root / key).stat(), target.stat()
                require((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino),
                        'Refusing to detach another model mount')
                run(['umount', str(target)], check=True, timeout=15)
    return {'model_roots_unbound': True}


def archive_arguments(config):
    """Explicit roots, also excluded when the volume is temporarily detached."""
    validate(config)
    roots = [TARGETS[key].lstrip('/') for key in config['roots']]
    # Verification may precede explicit removal of migration originals. Those
    # model-only directories must not return through a runtime state archive.
    return ['--exclude=' + path for root in roots for path in (root, root + '.pre-model-volume-*')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('bind', 'unbind', 'verify', 'inspect', 'exclusions', 'empty'))
    parser.add_argument('--configuration', type=Path, default=CONFIG)
    parser.add_argument('--volume-id')
    parser.add_argument('--filesystem-uuid')
    args = parser.parse_args()
    if args.action == 'empty':
        print(json.dumps(empty_stores()))
        return
    supplied = args.volume_id is not None or args.filesystem_uuid is not None
    if not supplied and not args.configuration.exists():
        require(args.action != 'bind', 'Model-volume configuration is missing')
        print(json.dumps({'model_volume_configured': False}))
        return
    config = validate({'schema': 1, 'volume_id': args.volume_id, 'filesystem_uuid': args.filesystem_uuid,
                       'roots': list(TARGETS)}) if supplied else validate(read(args.configuration))
    if args.action == 'bind':
        require(os.geteuid() == 0, 'Model-volume binding requires root')
        require(not (CONFIG.parent / 'model-storage-migration.json').exists(), 'Complete interrupted model migration before startup')
        import fcntl
        lock = plain('/run/agent-rocko/supervisor.lock')
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = bind(config)
            write_config(config)
    elif args.action == 'verify':
        result = verify_bindings(config)
    elif args.action == 'inspect':
        verify_volume(config)
        result = {'model_volume_verified': True}
    elif args.action == 'unbind':
        result = unbind(config)
    else:
        result = archive_arguments(config)
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f'Model storage refused: {error}', file=__import__('sys').stderr)
        raise SystemExit(2) from error
