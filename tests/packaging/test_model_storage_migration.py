"""Migration preserves Linux content/links, resumes, and refuses changed input."""
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location('migration', Path(__file__).resolve().parents[2] /
                                             'packaging/linux/migrate_model_storage.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


@pytest.fixture
def stores(tmp_path, monkeypatch):
    root = tmp_path / 'volume'
    root.mkdir()
    config = {'roots': ['models', 'downloads']}
    targets = {key: tmp_path / 'old' / key for key in config['roots']}
    for key, target in targets.items():
        target.mkdir(parents=True)
        (root / key).mkdir()
    monkeypatch.setattr(migration.volume, 'verify_volume', lambda *args: root)
    monkeypatch.setattr(migration.shutil, 'disk_usage', lambda *args: SimpleNamespace(free=8 * 1024**3))
    return config, targets, root


@pytest.mark.skipif(os.name == 'nt', reason='Linux symlink/hardlink metadata semantics')
def test_copy_retains_cross_store_hardlinks_and_links_then_resumes_without_recopy(stores):
    config, targets, root = stores
    original = targets['downloads'] / 'weight.bin'
    original.write_bytes(b'verified weights' * 100)
    os.link(original, targets['models'] / 'weight.bin')
    (targets['models'] / 'alias').symlink_to('weight.bin')
    first = migration.copy(config, targets, root)
    assert first['copied_bytes'] == original.stat().st_size
    assert (root / 'downloads/weight.bin').stat().st_ino == (root / 'models/weight.bin').stat().st_ino
    assert (root / 'models/alias').read_bytes() == original.read_bytes()
    assert migration.validate_copy(config, targets, root)['entries_verified'] == 3
    assert migration.copy(config, targets, root)['copied_bytes'] == 0
    assert original.exists()


@pytest.mark.parametrize('changed', ['source', 'destination'])
def test_changed_copy_never_authorizes_removing_original(stores, changed):
    config, targets, root = stores
    original = targets['models'] / 'weight.bin'
    original.write_bytes(b'original')
    migration.copy(config, targets, root)
    target = original if changed == 'source' else root / 'models/weight.bin'
    target.write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        migration.validate_copy(config, targets, root)
    assert original.exists()


def test_failed_copy_preserves_original_and_can_restart(stores, monkeypatch):
    config, targets, root = stores
    original = targets['models'] / 'weight.bin'
    original.write_bytes(b'original')
    sha = migration.sha
    monkeypatch.setattr(migration, 'sha', lambda path: 'bad')
    with pytest.raises(ValueError, match='verification failed'):
        migration.copy(config, targets, root)
    assert original.read_bytes() == b'original'
    assert not (root / '.migration-copy-complete.json').exists()
    assert not list(root.rglob('*.ar-copy-partial'))
    monkeypatch.setattr(migration, 'sha', sha)
    migration.copy(config, targets, root)
    assert migration.validate_copy(config, targets, root)['entries_verified'] == 1


def test_receipt_escape_is_refused(stores):
    _, _, root = stores
    receipt = root / '.migration.jsonl'
    receipt.write_text(json.dumps({'path': '../outside'}) + '\n')
    with pytest.raises(ValueError, match='Unsafe'):
        migration.load_receipts(receipt)


def test_interrupted_activation_keeps_originals_and_resumes_same_copy(stores, monkeypatch, tmp_path):
    config, targets, root = stores
    config.update(schema=1, volume_id='a' * 32, filesystem_uuid='01234567-89ab-cdef-0123-456789abcdef')
    (targets['models'] / 'weight.bin').write_bytes(b'weights')
    migration.copy(config, targets, root)
    state = tmp_path / 'state'
    rename = Path.rename
    interrupted = False

    def interrupt(path, destination):
        nonlocal interrupted
        result = rename(path, destination)
        if path == targets['models'] and not interrupted:
            interrupted = True
            raise KeyboardInterrupt()
        return result

    def bind(*args):
        for target in targets.values():
            Path(target).mkdir(exist_ok=True)
        return {'model_volume_verified': True}

    monkeypatch.setattr(Path, 'rename', interrupt)
    monkeypatch.setattr(migration.volume, 'bind', bind)
    with pytest.raises(KeyboardInterrupt):
        migration.activate(config, targets, root, state)
    assert (state / 'model-storage-migration.json').exists()
    assert (migration.retained_roots(config, targets)['models'] / 'weight.bin').read_bytes() == b'weights'
    result = migration.activate(config, targets, root, state)
    assert result['originals_retained']
    assert not (state / 'model-storage-migration.json').exists()
    assert json.loads((state / 'model-storage.json').read_bytes()) == config
    # Linux committed, but Windows may have lost the response/guard write.
    retained = migration.retained_roots(config, targets)['models'] / 'weight.bin'
    before = retained.stat().st_ino
    replay = migration.activate(config, targets, root, state)
    assert replay['activation_replayed'] and replay['originals_retained']
    assert retained.stat().st_ino == before and retained.read_bytes() == b'weights'


def test_activation_replay_refuses_a_different_installed_volume(stores, monkeypatch, tmp_path):
    config, targets, root = stores
    config.update(schema=1, volume_id='c' * 32, filesystem_uuid='01234567-89ab-cdef-0123-456789abcdef')
    (targets['models'] / 'weight.bin').write_bytes(b'weights')
    migration.copy(config, targets, root)
    state = tmp_path / 'state'
    monkeypatch.setattr(migration.volume, 'bind', lambda *args: {'model_volume_verified': True})
    migration.activate(config, targets, root, state)
    (state / 'model-storage.json').write_text(json.dumps({**config, 'volume_id': 'd' * 32}))
    with pytest.raises(ValueError, match='Installed model storage differs'):
        migration.activate(config, targets, root, state)
    assert (migration.retained_roots(config, targets)['models'] / 'weight.bin').read_bytes() == b'weights'


def test_cleanup_interruption_can_resume_without_recopied_or_lost_models(stores, monkeypatch, tmp_path):
    config, targets, root = stores
    config.update(schema=1, volume_id='b' * 32, filesystem_uuid='01234567-89ab-cdef-0123-456789abcdef')
    for key, path in targets.items():
        (path / 'weight.bin').write_bytes(key.encode())
    migration.copy(config, targets, root)
    state = tmp_path / 'state'
    monkeypatch.setattr(migration.volume, 'bind', lambda *args: {'model_volume_verified': True})
    monkeypatch.setattr(migration.volume, 'verify_bindings', lambda *args: {})
    migration.activate(config, targets, root, state)
    remove = migration.shutil.rmtree
    calls = 0

    def interrupt(path):
        nonlocal calls
        remove(path)
        calls += 1
        if calls == 1:
            raise KeyboardInterrupt()

    monkeypatch.setattr(migration.shutil, 'rmtree', interrupt)
    with pytest.raises(KeyboardInterrupt):
        migration.cleanup_originals(config, targets, root, state)
    monkeypatch.setattr(migration.shutil, 'rmtree', remove)
    assert migration.cleanup_originals(config, targets, root, state)['originals_removed']
    for key in config['roots']:
        assert (root / key / 'weight.bin').read_bytes() == key.encode()
