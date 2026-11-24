"""Identity and admission for the separate portable Linux runtime disk.

This disk is persistent installed software, never a disposable cache. User
conversations, accounts, projects and saved artifacts stay outside these roots.
No formatting, copying, deletion or fallback onto the app disk occurs here.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

if '_read' not in globals():
    from .source_tree_identity import _read, _chain


CONFIG = Path('/var/lib/agent-rocko/runtime-storage.json')
MARKER = '.agent-rocko-runtimes.json'
TARGETS = {
    'components': '/var/lib/agent-rocko/components/runtime',
    'releases': '/var/lib/agent-rocko/component-updates/releases',
    'sdk_runtimes': '/var/lib/agent-rocko/component-updates/runtimes',
    'managed': '/var/lib/agent-rocko/managed',
    'tts_cache': '/var/cache/agent-rocko/tts',
    'native_artifacts': '/var/cache/agent-rocko/artifacts',
}
MODEL_STORAGE_TARGETS = {
    'models': '/var/lib/agent-rocko/models', 'content': '/var/lib/agent-rocko/content',
    'huggingface': '/var/cache/agent-rocko/inference/vllm/huggingface',
    'downloads': '/var/cache/agent-rocko/component-packs',
    'views': '/var/lib/agent-rocko/component-pack-views',
}
MODEL_TARGETS = tuple(MODEL_STORAGE_TARGETS.values())


def validate_layout(targets=TARGETS, model_targets=MODEL_TARGETS):
    roots = [PurePosixPath(value) for value in targets.values()]
    require(len(roots) == len(set(roots)) and all(path.is_absolute()
        and '..' not in path.parts for path in roots), 'runtime roots must be distinct absolute paths')
    for index, root in enumerate(roots):
        for other in (*roots[index + 1:], *(PurePosixPath(value) for value in model_targets)):
            require(not root.is_relative_to(other) and not other.is_relative_to(root),
                'runtime and model roots must never overlap or nest')


def require(condition, message):
    if not condition:
        raise ValueError('Runtime storage: ' + message)


def plain(path):
    path = Path(os.path.abspath(path))
    for ancestor in (path, *path.parents):
        if ancestor.exists() or ancestor.is_symlink():
            _chain(ancestor)
            break
    return path


def validate_identity(value):
    require(type(value['schema']) is int and value['schema'] == 1, 'invalid disk identity schema')
    require(isinstance(value['volume_id'], str) and re.fullmatch('[0-9a-f]{32}', value['volume_id']),
        'invalid volume identity')
    require(isinstance(value['filesystem_uuid'], str) and re.fullmatch(
        '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', value['filesystem_uuid']), 'invalid filesystem identity')


def validate(value):
    validate_layout()
    require(isinstance(value, dict) and set(value) == {
        'schema', 'kind', 'volume_id', 'filesystem_uuid', 'roots'}, 'invalid configuration')
    require(value['kind'] == 'runtimes', 'wrong disk kind')
    validate_identity(value)
    roots = value['roots']
    require(isinstance(roots, list) and 1 <= len(roots) <= len(TARGETS)
        and all(isinstance(key, str) and key in TARGETS for key in roots)
        and len(set(roots)) == len(roots) and roots == sorted(roots),
        'invalid or unordered runtime roots')
    return value


def read_config(path=CONFIG):
    return validate(json.loads(_read(path, 16384)))


def read(path):
    return json.loads(_read(path, 8 * 1024 * 1024))


def write_config(config, path=CONFIG):
    validate(config)
    path = plain(path)
    if path.exists():
        require(read_config(path) == config, 'existing runtime configuration differs')
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.runtime-storage-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write((json.dumps(config, sort_keys=True) + '\n').encode())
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


def mount_root(config):
    validate(config)
    return Path('/mnt/wsl') / ('agent-rocko-runtimes-' + config['volume_id'])


def verify_volume(config, root=None, *, run=subprocess.run):
    validate(config)
    root = plain(root or mount_root(config))
    require(root.is_dir() and os.path.ismount(root),
        'configured runtimes.vhdx is not mounted; startup must not write into the app disk')
    result = run(['findmnt', '--json', '--target', str(root), '--output', 'TARGET,FSTYPE,UUID'],
        capture_output=True, text=True, check=False, timeout=15)
    require(result.returncode == 0, 'cannot inspect the runtime filesystem')
    rows = json.loads(result.stdout).get('filesystems', [])
    require(len(rows) == 1 and rows[0].get('target') == str(root)
        and rows[0].get('fstype') == 'ext4' and rows[0].get('uuid') == config['filesystem_uuid'],
        'mounted filesystem identity differs')
    require(read_config(root / MARKER) == config, 'disk belongs to a different runtime configuration')
    device = root.stat().st_dev
    for key in config['roots']:
        source = plain(root / key)
        require(source.is_dir() and source.stat().st_dev == device
            and not os.path.ismount(source), 'runtime source is missing or replaced: ' + key)
    return root


def binding_plan(config, root=None, *, targets=None, run=subprocess.run):
    """Inspect every root before authorizing any bind; never hide existing data."""
    root = verify_volume(config, root, run=run)
    targets = TARGETS if targets is None else targets
    require(set(config['roots']).issubset(targets) and set(targets).issubset(TARGETS),
        'incomplete or unknown runtime target layout')
    rows = []
    for key in config['roots']:
        source, target = plain(root / key), plain(targets[key])
        if os.path.ismount(target):
            before, after = source.stat(), target.stat()
            require((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino),
                'another filesystem occupies ' + str(target))
            mounted = True
        else:
            require(not target.exists() or (target.is_dir() and not any(target.iterdir())),
                'existing runtime files require explicit verified migration: ' + str(target))
            mounted = False
        rows.append({'root': key, 'source': str(source), 'target': str(target), 'mounted': mounted})
    return rows


def verify_bindings(config, root=None, targets=None, *, run=subprocess.run):
    rows = binding_plan(config, root, targets=targets, run=run)
    require(all(row['mounted'] for row in rows), 'runtime directory bindings are incomplete')
    return {'runtime_volume_verified': True, 'volume_id': config['volume_id'],
        'roots': config['roots'], 'fallback_to_app_disk': False}


def startup_status(configuration=CONFIG, *, root=None, targets=None, run=subprocess.run):
    path = Path(configuration)
    fence = path.with_name('runtime-storage-migration.json')
    require(not fence.exists() and not fence.is_symlink(), 'an interrupted runtime migration requires recovery')
    if not path.exists() and not path.is_symlink():
        return {'runtime_volume_configured': False}
    config = read_config(path)
    return {'runtime_volume_configured': True,
        **verify_bindings(config, root, targets=targets, run=run)}


@contextmanager
def stopped(lock=Path('/run/agent-rocko/supervisor.lock')):
    import fcntl
    lock = plain(lock)
    lock.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(not lock.with_name('supervisor.pid').exists(), 'complete orderly application shutdown first')
        yield
    finally:
        os.close(descriptor)


def bind(config, root=None, targets=None, *, run=subprocess.run):
    """Bind only preflighted empty roots; roll back our own mounts on failure.

    The caller must hold stopped(). Existing valid bindings are retained.
    """
    rows = binding_plan(config, root, targets=targets, run=run)
    mounted = []
    try:
        for row in rows:
            if row['mounted']:
                continue
            target = plain(row['target'])
            require(not target.exists() or (target.is_dir() and not any(target.iterdir())),
                'runtime target changed after preflight')
            target.mkdir(parents=True, exist_ok=True)
            # A timed-out or failed command may still have mounted the target.
            # Record intent first; recovery inspects actual ownership below.
            mounted.append(row)
            run(['mount', '--bind', row['source'], str(target)], check=True, timeout=15)
        return verify_bindings(config, root, targets=targets, run=run)
    except BaseException as error:
        failures = []
        for row in reversed(mounted):
            try:
                if not os.path.ismount(row['target']):
                    continue
                source, target = plain(row['source']).stat(), plain(row['target']).stat()
                require((source.st_dev, source.st_ino) == (target.st_dev, target.st_ino),
                    'mount changed during runtime binding recovery')
                run(['umount', row['target']], check=True, timeout=15)
            except (OSError, ValueError, subprocess.SubprocessError) as cleanup:
                failures.append(str(cleanup))
        if failures:
            raise ValueError('Runtime storage binding failed; own mount cleanup needs attention: '
                + '; '.join(failures)) from error
        raise


def unbind(config, root=None, *, targets=None, run=subprocess.run):
    """Caller holds stopped(); inspect all bindings before removing any."""
    rows = binding_plan(config, root, targets=targets, run=run)
    for row in reversed(rows):
        if row['mounted']:
            source, target = plain(row['source']).stat(), plain(row['target']).stat()
            require((source.st_dev, source.st_ino) == (target.st_dev, target.st_ino),
                'runtime binding changed before unmount')
            run(['umount', row['target']], check=True, timeout=15)
    return {'runtime_roots_unbound': True, 'volume_id': config['volume_id']}


def empty_stores(targets=TARGETS):
    for value in targets.values():
        root = plain(value)
        require(not os.path.ismount(root), 'runtime store is already mounted')
        if root.exists():
            require(root.is_dir(), 'runtime store is not a directory')
            for directory, directories, files in os.walk(root, followlinks=False):
                require(Path(directory).stat().st_dev == root.stat().st_dev and not files
                    and all(not (Path(directory) / name).is_symlink() for name in directories),
                    'existing runtimes require explicit migration before empty activation')
    return {'runtime_stores_empty': True}


def runtime_storage_main():
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('empty', 'inspect', 'verify', 'bind', 'unbind'))
    parser.add_argument('--configuration', type=Path, default=CONFIG)
    parser.add_argument('--volume-id')
    parser.add_argument('--filesystem-uuid')
    args = parser.parse_args()
    require(sys.platform == 'linux' and os.geteuid() == 0 and sys.flags.isolated,
        'use the installed isolated Linux interpreter as root')
    if args.action == 'empty':
        print(json.dumps(empty_stores()), flush=True)
        return
    config = read_config(args.configuration)
    if args.volume_id is not None or args.filesystem_uuid is not None:
        require(config['volume_id'] == args.volume_id and config['filesystem_uuid'] == args.filesystem_uuid,
            'Windows and Linux runtime identities differ')
    if args.action in {'bind', 'verify'}:
        fence = CONFIG.with_name('runtime-storage-migration.json')
        require(not fence.exists() and not fence.is_symlink(), 'complete runtime migration before startup')
    if args.action == 'inspect':
        verify_volume(config)
        result = {'runtime_volume_verified': True}
    elif args.action == 'verify':
        result = verify_bindings(config)
    else:
        with stopped():
            result = bind(config) if args.action == 'bind' else unbind(config)
            if args.action == 'bind':
                write_config(config)
    print(json.dumps(result), flush=True)
