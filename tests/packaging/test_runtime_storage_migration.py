"""Runtime copy/activation keeps one owner scope and resumes retained roots."""
from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from agent_rocko import runtime_storage as runtime

SPEC = importlib.util.spec_from_file_location('runtime_migration',
    Path(__file__).resolve().parents[2] / 'packaging/linux/migrate_model_storage.py')
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


@pytest.fixture
def stores(tmp_path, monkeypatch):
    root = tmp_path / 'volume'
    root.mkdir()
    config = {'schema': 1, 'kind': 'runtimes', 'roots': ['components', 'sdk_runtimes'],
        'volume_id': 'c' * 32, 'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef'}
    targets = {key: tmp_path / 'old' / key for key in config['roots']}
    for key, path in targets.items():
        path.mkdir(parents=True)
        (root / key).mkdir()
    (targets['components'] / 'library.bin').write_bytes(b'library bytes')
    state = tmp_path / 'state'
    monkeypatch.setattr(runtime, 'verify_volume', lambda *args: root)
    monkeypatch.setattr(migration.shutil, 'disk_usage', lambda *args: SimpleNamespace(free=8 * 1024**3))
    events = []
    active = []
    def bind(*args):
        events.append('bind')
        for target in targets.values():
            target.mkdir(exist_ok=True)
        return {'runtime_volume_verified': True}
    monkeypatch.setattr(runtime, 'bind', bind)
    @contextmanager
    def guard(_state, *, runtime_sources):
        events.append(('guard-enter', dict(runtime_sources)))
        active.append(True)
        # Real owner leases create directories/files before inventory.
        directory = runtime_sources['sdk_runtimes'] / 'cli.codex'
        directory.mkdir(exist_ok=True)
        descriptor = os.open(directory / 'update.lock', os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        try:
            yield
        finally:
            active.pop()
            events.append('guard-exit')
    return config, targets, root, state, guard, events, active


def test_guard_created_entries_are_copied_and_held_through_activation(stores, monkeypatch):
    config, targets, root, state, guard, events, active = stores
    copy, activate = migration.copy, migration.activate
    def checked_copy(*args, **kwargs):
        assert active
        return copy(*args, **kwargs)
    def checked_activate(*args, **kwargs):
        assert active
        return activate(*args, **kwargs)
    monkeypatch.setattr(migration, 'copy', checked_copy)
    monkeypatch.setattr(migration, 'activate', checked_activate)
    result = migration.migrate_runtime(config, 1024**2, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert result['originals_retained'] and events[-1] == 'guard-exit'
    assert (root / 'sdk_runtimes/cli.codex/update.lock').is_file()
    assert (migration.retained_roots(config, targets, storage=runtime, kind='runtime')['components']
        / 'library.bin').read_bytes() == b'library bytes'
    assert not (state / 'runtime-storage-migration.json').exists()


def test_runtime_rename_interruption_resumes_locks_on_retained_originals(stores, monkeypatch):
    config, targets, root, state, guard, events, _active = stores
    rename = Path.rename
    def interrupted(path, destination):
        result = rename(path, destination)
        if path == targets['components']:
            raise KeyboardInterrupt()
        return result
    monkeypatch.setattr(Path, 'rename', interrupted)
    with pytest.raises(KeyboardInterrupt):
        migration.migrate_runtime(config, 1024**2, storage=runtime, targets=targets,
            root=root, state=state, guard=guard)
    assert (state / 'runtime-storage-migration.json').is_file()
    monkeypatch.setattr(Path, 'rename', rename)
    events.clear()
    result = migration.migrate_runtime(config, None, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert result['originals_retained']
    assert events[0][1]['components'] == migration.retained_roots(config, targets,
        storage=runtime, kind='runtime')['components']
    assert not (state / 'runtime-storage-migration.json').exists()
    # Windows guard publication may have been interrupted after Linux commit.
    events.clear()
    monkeypatch.setattr(migration, 'copy', lambda *args, **kwargs: pytest.fail('Do not recopy activated runtime disk'))
    replay = migration.migrate_runtime(config, None, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert replay['activation_replayed']
    assert events[0] == 'bind' and events[1][0] == 'guard-enter'


def test_runtime_budget_failure_copies_nothing_and_leaves_no_startup_fence(stores):
    config, targets, root, state, guard, _events, _active = stores
    with pytest.raises(ValueError, match='budget'):
        migration.migrate_runtime(config, 1, storage=runtime, targets=targets,
            root=root, state=state, guard=guard)
    assert not (state / 'runtime-storage-migration.json').exists()
    assert not (root / '.migration.jsonl').exists()
    assert (targets['components'] / 'library.bin').read_bytes() == b'library bytes'


@pytest.mark.parametrize('batch_entries, remaining', [(1, 1), (None, 10)])
def test_interrupted_copy_resumes_with_only_remaining_space_and_discards_own_partial(stores, monkeypatch,
                                                                                     batch_entries, remaining):
    """Source351 batches receipts: a kill loses only the receipts not yet written, and those entries are copied again
    on resume. With a receipt written per entry the resume needs only the unreceipted byte; with the default batch
    nothing was receipted before the kill, so the resume needs and copies all ten bytes again."""
    config, targets, root, state, guard, _events, _active = stores
    if batch_entries is not None:
        monkeypatch.setattr(migration, 'BATCH_ENTRIES', batch_entries)
    (targets['components'] / 'library.bin').unlink()
    for name, data in [('a', b'abcdef'), ('b', b'ghi'), ('c', b'j')]:
        (targets['components'] / name).write_bytes(data)
    sha = migration.sha
    def interrupt(path):
        if path.stat().st_size == 1:
            raise KeyboardInterrupt('Simulate power loss with an uncommitted staging file')
        return sha(path)
    monkeypatch.setattr(migration, 'sha', interrupt)
    with pytest.raises(KeyboardInterrupt):
        migration.migrate_runtime(config, 10, storage=runtime, targets=targets,
            root=root, state=state, guard=guard)
    assert (state / 'runtime-storage-migration.json').exists()
    assert list((root / '.migration-partials').glob('*.part'))
    requirement = migration.copy_requirements(config, targets, root, storage=runtime, kind='runtime')
    assert requirement['unique_file_bytes'] == 10 and requirement['remaining_file_bytes'] == remaining
    monkeypatch.setattr(migration, 'sha', sha)
    if remaining > 1:
        with pytest.raises(ValueError, match='budget'):
            migration.migrate_runtime(config, remaining - 1, storage=runtime, targets=targets,
                root=root, state=state, guard=guard)
    result = migration.migrate_runtime(config, remaining, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert result['copied_bytes'] == remaining and result['originals_retained']
    assert not list((root / '.migration-partials').glob('*.part'))
    assert (root / 'components/c').read_bytes() == b'j'


def test_abort_before_activation_releases_fence_and_keeps_originals_usable(stores):
    config, targets, root, state, guard, _events, _active = stores
    runtime.write_config(config, state / 'runtime-storage-migration.json')
    result = migration.abort_runtime(config, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert result == {'migration_aborted': True, 'originals_untouched': True,
        'partial_volume_retained': True, 'volume_unverified': False}
    assert (targets['components'] / 'library.bin').read_bytes() == b'library bytes'
    assert runtime.startup_status(state / 'runtime-storage.json') == {'runtime_volume_configured': False}


def test_abort_missing_partial_disk_uses_exact_fence_and_untouched_root_disk_proof(stores, monkeypatch):
    config, targets, root, state, guard, _events, _active = stores
    runtime.write_config(config, state / 'runtime-storage-migration.json')
    def missing(*args):
        raise ValueError('The uncommitted runtime VHD is missing')
    monkeypatch.setattr(runtime, 'verify_volume', missing)
    result = migration.abort_runtime(config, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert result['volume_unverified'] and result['originals_untouched']
    assert (targets['components'] / 'library.bin').read_bytes() == b'library bytes'
    assert runtime.startup_status(state / 'runtime-storage.json') == {'runtime_volume_configured': False}
    with pytest.raises(ValueError, match='exact root-disk migration fence'):
        migration.abort_runtime(config, storage=runtime, targets=targets,
            root=root, state=state, guard=guard)


@pytest.mark.parametrize('begun', ['retained_original', 'committed_marker'])
def test_abort_refuses_once_activation_has_begun(stores, begun):
    config, targets, root, state, guard, _events, _active = stores
    runtime.write_config(config, state / 'runtime-storage-migration.json')
    if begun == 'retained_original':
        targets['components'].rename(migration.retained_roots(config, targets,
            storage=runtime, kind='runtime')['components'])
    else:
        runtime.write_config(config, root / '.migration-activated.json')
    with pytest.raises(ValueError, match='Activation has begun'):
        migration.abort_runtime(config, storage=runtime, targets=targets, root=root, state=state, guard=guard)
    assert (state / 'runtime-storage-migration.json').exists()


@pytest.mark.skipif(os.name == 'nt', reason='Linux mode/uid/gid and symlink semantics')
def test_runtime_profile_preserves_root_modes_empty_dirs_and_links(stores):
    config, targets, root, state, guard, _events, _active = stores
    original = targets['components'] / 'library.bin'
    os.link(original, targets['sdk_runtimes'] / 'same-library.bin')
    (targets['components'] / 'alias').symlink_to('library.bin')
    (targets['components'] / 'empty').mkdir(mode=0o710)
    targets['components'].chmod(0o750)
    migration.migrate_runtime(config, 1024**2, storage=runtime, targets=targets,
        root=root, state=state, guard=guard)
    assert (root / 'components/library.bin').stat().st_ino == (root / 'sdk_runtimes/same-library.bin').stat().st_ino
    assert (root / 'components/alias').readlink() == Path('library.bin')
    assert migration.ownership(root / 'components') == [os.getuid(), os.getgid(), 0o750]
    assert migration.ownership(root / 'components/empty') == [os.getuid(), os.getgid(), 0o710]
