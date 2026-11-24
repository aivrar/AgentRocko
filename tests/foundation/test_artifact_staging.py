"""Interrupted-import cleanup must prove ownership, never infer it from age."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys

import pytest

from agent_rocko.artifact_staging import ImportStaging, staging_apply, staging_preview
from agent_rocko.product_artifacts import ProductArtifactConflict, ProductArtifactStore
from .test_product_artifacts import _put


def crashed_import(store):
    script = """
import os, sys
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.artifact_staging import ImportStaging
stage = ImportStaging(ProductArtifactStore(sys.argv[1]), 6)
stage.output.write(b'orphan')
stage.output.flush()
os._exit(0)
"""
    result = subprocess.run([sys.executable, "-c", script, str(store.root)],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[2] / "src")},
        capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_cleanup_skips_live_owner_allows_other_imports_and_reclaims_after_exit(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    other = ProductArtifactStore(store.root)
    stage = ImportStaging(store, 6)
    try:
        stage.output.write(b'active')
        stage.output.flush()
        saved = _put(other, b'committed')
        crashed_import(other)
        legacy = store.temporary_root / '.artifact-legacy.tmp'
        legacy.write_bytes(b'unknown ownership')
        preview = staging_preview(other)
        assert preview['candidate_count'] == 1 and preview['reclaimable_bytes'] == 6
        assert preview['active_imports'] == 1 and preview['unreviewed_entries'] == 1
        result = staging_apply(other, preview['review_sha256'])
        assert result['freed_bytes'] == 6 and result['owners_removed'] == 1
        assert stage.path.read_bytes() == b'active'
        assert store.verify(saved.artifact_id) == saved
        assert legacy.read_bytes() == b'unknown ownership'
    finally:
        stage.close()
    assert list(store.temporary_root.iterdir()) == [legacy]


def test_changed_review_refuses_before_deleting_anything(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    crashed_import(store)
    preview = staging_preview(store)
    path, = store.temporary_root.glob('.import-*.tmp')
    path.write_bytes(b'edited')
    with pytest.raises(ProductArtifactConflict, match='changed'):
        staging_apply(store, preview['review_sha256'])
    assert path.read_bytes() == b'edited'
    assert len(list(store.temporary_root.iterdir())) == 2


def test_nonregular_temporary_file_is_not_reclaimed(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    crashed_import(store)
    path, = store.temporary_root.glob('.import-*.tmp')
    path.unlink()
    path.mkdir()
    (path / 'keep.txt').write_bytes(b'keep')
    preview = staging_preview(store)
    assert preview['candidate_count'] == 0 and preview['unreviewed_entries'] == 1
    assert (path / 'keep.txt').read_bytes() == b'keep'


def test_creation_commit_failure_closes_locks_and_removes_only_new_files(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    original = store._connection
    created = []
    from agent_rocko import artifact_staging
    mkstemp = artifact_staging.tempfile.mkstemp

    def capture(**kwargs):
        result = mkstemp(**kwargs)
        created.append(result[0])
        return result

    @contextmanager
    def failed_commit():
        with original() as connection:
            class Connection:
                @property
                def in_transaction(self):
                    return connection.in_transaction

                def execute(self, sql):
                    if sql == 'COMMIT':
                        raise OSError('simulated creation commit failure')
                    return connection.execute(sql)
            yield Connection()

    monkeypatch.setattr(store, '_connection', failed_commit)
    monkeypatch.setattr(artifact_staging.tempfile, 'mkstemp', capture)
    with pytest.raises(OSError, match='creation commit'):
        ImportStaging(store, 6)
    assert not tuple(store.temporary_root.iterdir())
    with pytest.raises(OSError):
        os.fstat(created[0])


def test_temp_name_collision_never_deletes_existing_file(tmp_path, monkeypatch):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    owner = store.temporary_root / '.import-fixed123.owner'
    existing = owner.with_suffix('.tmp')
    existing.write_bytes(b'existing')
    monkeypatch.setattr('agent_rocko.artifact_staging.tempfile.mkstemp',
        lambda **kwargs: (os.open(owner, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600), str(owner)))
    with pytest.raises(FileExistsError):
        ImportStaging(store, 6)
    assert existing.read_bytes() == b'existing' and not owner.exists()


def test_public_cleanup_requires_manage_scope_and_exact_review(tmp_path):
    from agent_rocko.product_application_services import build_core_product_application_services
    from .test_product_application_services import _context

    store = ProductArtifactStore(tmp_path / 'artifacts')
    crashed_import(store)
    registry = build_core_product_application_services(lambda: {'status': 'ready'}, artifact_store=store)
    review = registry.invoke('artifacts.manage', _context('inspect', 'artifacts:manage'),
                            {'action': 'staging_preview'})
    assert review.ok and review.result['candidate_count'] == 1
    payload = {'action': 'staging_clear', 'review_sha256': review.result['review_sha256']}
    denied = registry.invoke('artifacts.manage', _context('denied', 'artifacts:read'), payload)
    assert denied.status == 403
    wrong_capability = registry.invoke('artifacts.read', _context('read-only', 'artifacts:read'), payload)
    assert not wrong_capability.ok
    assert len(tuple(store.temporary_root.iterdir())) == 2
    result = registry.invoke('artifacts.manage', _context('clear', 'artifacts:manage'), payload)
    assert result.ok and result.result['freed_bytes'] == 6
    assert not tuple(store.temporary_root.iterdir())
