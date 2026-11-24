"""Streaming import/copy checks retain every full tree integrity barrier."""
import os
from pathlib import Path

import pytest

from agent_rocko.component_packs import _pack_tree_fingerprint
from agent_rocko.component_transaction import ComponentDriverError
from .test_component_packs import _pack, _runtime, _use_pack_store


@pytest.mark.skipif(os.name != 'posix', reason='POSIX change-time and immutable hardlinks')
def test_readonly_shared_pack_hashes_once_across_every_tree_barrier(tmp_path, monkeypatch):
    manager, authority, legacy, *_ = _runtime(tmp_path)
    pack = _use_pack_store(manager, legacy)
    original = pack._hash_file
    reads = []
    def count(path, **kwargs):
        reads.append(path)
        return original(path, **kwargs)
    monkeypatch.setattr(pack, '_hash_file', count)
    review = manager.review(['cli.codex'], confirm_expensive=True)
    installed = manager.install(review, accepted_license_sha256=review['required_license_acceptances'],
        confirmed=True, operation_id='reuse-shared-checksum')
    assert len(reads) == 2  # Both distinct pack blobs, including the SBOM.
    from agent_rocko.component_transaction import ComponentTransactionJournalStore
    receipt = ComponentTransactionJournalStore(authority.state_root).load(installed['transaction_id'])['steps'][0]['receipt']
    manager._driver('cli.codex').verify_committed(receipt)
    assert manager.verify('cli.codex')['verified_files'] == 2
    assert len(reads) == 2
    view = manager.install_root / 'components/cli.codex/bin/codex'
    before = view.stat()
    view.chmod(0o600)
    view.write_bytes(b'x' * before.st_size)
    os.utime(view, ns=(before.st_atime_ns, before.st_mtime_ns))
    view.chmod(0o400)
    with pytest.raises(ComponentDriverError, match='shared file verification'):
        manager._driver('cli.codex').verify_committed(receipt)


def test_transaction_and_recovery_keep_all_full_content_barriers(tmp_path, monkeypatch):
    manager, authority, *_ = _runtime(tmp_path)
    review = manager.review(['cli.codex'], confirm_expensive=True)
    opened = []
    original = Path.open

    def observe(path, *args, **kwargs):
        if path.name == 'codex' and path.is_relative_to(tmp_path / 'installed'):
            opened.append(str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', observe)
    installed = manager.install(review, accepted_license_sha256=review['required_license_acceptances'],
                                confirmed=True, operation_id='bounded-hash-check')
    # The completed transaction must still fully hash all five exact trees.
    assert len(opened) == 5
    assert any('/stage/' in name.replace('\\', '/') for name in opened)
    assert any('/components/cli.codex/' in name.replace('\\', '/') and '/stage/' not in name.replace('\\', '/') for name in opened)
    from agent_rocko.component_transaction import ComponentTransactionJournalStore
    journal = ComponentTransactionJournalStore(authority.state_root).load(installed['transaction_id'])
    driver = manager._driver('cli.codex')
    driver.verify_committed(journal['steps'][0]['receipt'])
    assert len(opened) == 6


@pytest.mark.parametrize('mutation', ['same_size_restore_mtime', 'replace_inode', 'extra_file', 'missing_file', 'mode', 'symlink'])
def test_repeated_tree_verification_rejects_changes(tmp_path, mutation):
    if mutation in {'mode', 'symlink'} and os.name != 'posix':
        pytest.skip('POSIX mode/link semantics')
    root = tmp_path / 'tree'
    (root / 'bin').mkdir(parents=True)
    (root / 'sbom').mkdir()
    file = root / 'bin/codex'
    file.write_bytes(b'abc')
    (root / 'sbom/cyclonedx.json').write_bytes(b'{}')
    (root / 'pack-manifest.json').write_bytes(b'{}')
    for path in (file, root / 'sbom/cyclonedx.json', root / 'pack-manifest.json'):
        path.chmod(0o400)
    lock = _pack(b'abc', b'{}')
    assert _pack_tree_fingerprint(root, lock) == _pack_tree_fingerprint(root, lock)
    before = file.stat()
    file.chmod(0o600)
    if mutation == 'same_size_restore_mtime':
        file.write_bytes(b'xyz')
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    elif mutation == 'replace_inode':
        replacement = root / 'changed'
        replacement.write_bytes(b'xyz')
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, file)
    elif mutation == 'extra_file':
        (root / 'unexpected').write_bytes(b'x')
    elif mutation == 'missing_file':
        file.unlink()
    elif mutation == 'symlink':
        file.unlink()
        file.symlink_to(root / 'sbom/cyclonedx.json')
    if file.exists() and not file.is_symlink() and mutation != 'mode':
        file.chmod(0o400)
    with pytest.raises(ComponentDriverError):
        _pack_tree_fingerprint(root, lock)


def test_projection_copy_hash_refuses_wrong_bytes_before_publication(tmp_path):
    manager, *_ = _runtime(tmp_path)
    driver = manager._driver('cli.codex')
    file = tmp_path / 'changed-content'
    entry = manager.locks['cli.codex']['files'][0]
    file.write_bytes(b'x' * entry['size_bytes'])
    with pytest.raises(ComponentDriverError, match='copy failed integrity'):
        driver._ensure_shared_projection(file, entry)
    assert not driver._projection_path(entry).exists()
    assert not list(driver._projection_root.rglob('*.tmp'))


def test_cold_import_checks_expected_digest_before_publishing(tmp_path):
    manager, _, artifacts, _lock, payload, _sbom = _runtime(tmp_path)
    driver = manager._driver('cli.codex')
    entry = manager.locks['cli.codex']['files'][0]
    source = tmp_path / 'payload.bin'
    source.write_bytes(b'x' * len(payload))
    with pytest.raises(ComponentDriverError, match="exact lock"):
        driver._artifact_for(source, entry)
    import hashlib
    with pytest.raises(KeyError):
        artifacts.require('sha256:' + hashlib.sha256(source.read_bytes()).hexdigest())
