"""Install-time manager reads retain ownership outside transaction drivers."""
from contextlib import contextmanager

import pytest

from agent_rocko import component_packs as packs
from agent_rocko.component_transaction import (
    ComponentDriverError, ComponentTransactionExecutor, ComponentTransactionJournalStore,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_isolated_python_runtime import runtime_fixture
from .test_python_assembly_io_admission import composition, make_assembler, request, release, MIB
from agent_rocko.resource_contracts import ResourceVector
import time


def fixture(tmp_path, monkeypatch):
    comp, broker = composition(tmp_path / 'broker', monkeypatch)
    real = make_assembler(comp, monkeypatch)
    (tmp_path / 'pack').mkdir()
    manager, authority, _, fake = runtime_fixture(tmp_path / 'pack')
    for item in manager.locks['inference.vllm']['files']:
        item['source_uri'] = 'ar-bundled://product/' + item['relative_path']
    fake.preflight = real.preflight
    fake.file_phase = real.file_phase
    review = manager.review(['inference.vllm'], confirm_expensive=True)
    return manager, authority, broker, real, fake, review


def perform(manager, review, *, cancelled=lambda: False):
    return manager.install(review, accepted_license_sha256={}, confirmed=True,
                           operation_id='outer-read-install', cancellation_requested=cancelled)


@pytest.mark.parametrize('cache_hit', [False, True])
def test_review_and_storage_reads_have_live_io_owner(tmp_path, monkeypatch, cache_hit):
    manager, authority, broker, real, fake, review = fixture(tmp_path, monkeypatch)
    checks = []
    original_hash = packs.SharedBlobPackInstallDriver._hash_file
    original_execute = ComponentTransactionExecutor.execute

    def source_hash(path, **kwargs):
        # Bundled sources are numeric files in the fixture, not projections.
        if path.parent == tmp_path / 'pack':
            active = broker.active_leases()
            assert len(active) == 1, 'review source read has no resource owner'
            req = active[0].receipt.request
            assert req.requested.io_read_bytes_per_second > 0
            assert 'outer-read-install' in req.operation_id
            assert kwargs.get('cancel_check') is not None
            checks.append('source')
        return original_hash(path, **kwargs)

    def execute(*args, **kwargs):
        result = original_execute(*args, **kwargs)
        fresh = ProductArtifactStore(manager.artifact_store.root)
        manager.artifact_store = fresh
        manifests = [fresh.require('sha256:' + f['sha256'])
                     for f in manager.locks['inference.vllm']['files']]
        if cache_hit:
            for m in manifests:
                fresh.verify(m.artifact_id)
        original_verify = fresh.verify
        original_blob_hash = fresh._hash_file

        def blob_hash(path, **kw):
            assert not cache_hit, 'cached verification unexpectedly rehashed'
            assert broker.active_leases()
            assert kw.get('cancel_check') is not None
            checks.append('cas-hash')
            return original_blob_hash(path, **kw)

        def verify(artifact_id, **kw):
            active = broker.active_leases()
            assert len(active) == 1, 'storage report has no resource owner'
            assert active[0].receipt.request.requested.io_read_bytes_per_second > 0
            assert kw.get('cancel_check') is not None
            checks.append('cas')
            return original_verify(artifact_id, **kw)

        monkeypatch.setattr(fresh, '_hash_file', blob_hash)
        monkeypatch.setattr(fresh, 'verify', verify)
        return result

    monkeypatch.setattr(packs.SharedBlobPackInstallDriver, '_hash_file', staticmethod(source_hash))
    monkeypatch.setattr(ComponentTransactionExecutor, 'execute', execute)
    result = perform(manager, review)
    assert result['status'] == 'installed'
    assert checks.count('source') == 6 and checks.count('cas') == 6
    assert checks.count('cas-hash') == (0 if cache_hit else 6)
    assert not broker.active_leases()


@pytest.mark.parametrize('boundary', ['review', 'report'])
def test_cancellation_preserves_real_transaction_state(tmp_path, monkeypatch, boundary):
    manager, authority, broker, real, fake, review = fixture(tmp_path, monkeypatch)
    cancelled = False
    original_hash = packs.SharedBlobPackInstallDriver._hash_file
    original_execute = ComponentTransactionExecutor.execute

    def source_hash(path, **kwargs):
        nonlocal cancelled
        if path.parent == tmp_path / 'pack':
            cancelled = True
        return original_hash(path, **kwargs)

    def execute(*args, **kwargs):
        nonlocal cancelled
        result = original_execute(*args, **kwargs)
        cancelled = True
        return result

    if boundary == 'review':
        monkeypatch.setattr(packs.SharedBlobPackInstallDriver, '_hash_file', staticmethod(source_hash))
    else:
        monkeypatch.setattr(ComponentTransactionExecutor, 'execute', execute)
        monkeypatch.setattr(manager, '_installed_storage_report', lambda *a, **k: pytest.fail('read after cancel'))
    with pytest.raises(ComponentDriverError, match='cancelled' if boundary == 'review' else 'completed.*storage report'):
        perform(manager, review, cancelled=lambda: cancelled)
    journals = ComponentTransactionJournalStore(manager.state_authority.state_root).list()
    if boundary == 'review':
        assert journals == []
    else:
        assert len(journals) == 1 and journals[0]['phase'] == 'completed'
        assert authority.load()['components']['inference.vllm']['status'] == 'installed'
        assert manager.installation_status('outer-read-install', journals[0]['plan_digest'])['phase'] == 'completed'
    assert not broker.active_leases()


def test_committed_cleanup_refusal_recovers_after_pressure_clears(tmp_path, monkeypatch):
    manager, authority, broker, real, fake, review = fixture(tmp_path, monkeypatch)
    refuse = True

    @contextmanager
    def phase(receipt, **kwargs):
        if kwargs['phase'] == 'cleanup' and refuse:
            raise ComponentDriverError('isolated runtime file phase unavailable: host_pressure_loading')
        with real.file_phase(receipt, **kwargs) as check:
            yield check

    fake.file_phase = phase
    with pytest.raises(Exception, match='committed but cleanup needs recovery'):
        perform(manager, review)
    journals = ComponentTransactionJournalStore(manager.state_authority.state_root).list()
    assert len(journals) == 1 and journals[0]['phase'] == 'recovery_required'
    assert authority.load()['components']['inference.vllm']['status'] == 'installed'
    assert not broker.active_leases()
    refuse = False
    manager.recover()
    assert ComponentTransactionJournalStore(manager.state_authority.state_root).list()[0]['phase'] == 'completed'
    assert not broker.active_leases()


@pytest.mark.parametrize('boundary', ['capacity', 'cas_read'])
def test_report_failure_after_commit_keeps_installed_result(tmp_path, monkeypatch, boundary):
    manager, authority, broker, real, fake, review = fixture(tmp_path, monkeypatch)
    original_execute = ComponentTransactionExecutor.execute
    cancelled = False
    occupied = None
    reads = []

    def execute(*args, **kwargs):
        nonlocal occupied
        result = original_execute(*args, **kwargs)
        if boundary == 'capacity':
            occupied = broker.admit(request('occupied-report',
                ResourceVector(0, 0, 0, 112 * MIB, 56 * MIB, {}), kind='verification'),
                now_ns=time.time_ns()).receipt
        else:
            # A fresh store has no warmed verification cache.
            fresh = ProductArtifactStore(manager.artifact_store.root)
            manager.artifact_store = fresh
            original_hash = fresh._hash_file

            def hash_blob(path, **kw):
                nonlocal cancelled
                assert kw.get('cancel_check') is not None
                assert broker.active_leases()
                reads.append(str(path))
                cancelled = True
                return original_hash(path, **kw)

            monkeypatch.setattr(fresh, '_hash_file', hash_blob)
        return result

    monkeypatch.setattr(ComponentTransactionExecutor, 'execute', execute)
    with pytest.raises(ComponentDriverError, match='completed.*storage report'):
        perform(manager, review, cancelled=lambda: cancelled)
    journal = ComponentTransactionJournalStore(manager.state_authority.state_root).list()[0]
    assert journal['phase'] == 'completed'
    assert authority.load()['components']['inference.vllm']['status'] == 'installed'
    assert len(reads) == (1 if boundary == 'cas_read' else 0)
    if occupied is not None:
        release(broker, occupied)
    assert not broker.active_leases()
