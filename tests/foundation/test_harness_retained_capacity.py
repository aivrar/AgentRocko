import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_artifact_capacity import HarnessArtifactCapacityError
from agent_rocko.agent_graph_archive import AgentGraphArchive, main
from agent_rocko.durable_agent_graph import DurableAgentGraphConflict
import agent_rocko.durable_agent_graph as graph_module
from tests.foundation.test_durable_agent_graph import _authority, _root_and_child
from tests.foundation.test_agent_graph_streaming import graph


def test_capacity_serializes_concurrent_publishers_and_preserves_existing_reads(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=12)
    def put(i):
        try:
            return store.put_text(str(i) * 4)
        except HarnessArtifactCapacityError:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(put, range(8)))
    retained = [r for r in results if r is not None]
    assert len(retained) == 3
    assert store.capacity.status()['reserved_bytes'] == 12
    assert store.capacity.status()['pressure'] == 'exhausted'
    for item in retained:
        assert store.put_bytes(store.read(item), media_type=item.media_type) == item
    reopened = ImmutableHarnessArtifactStore(tmp_path, max_bytes=12)
    assert reopened.capacity.status() == store.capacity.status()


def test_interrupted_reservation_is_reused_without_reclaiming_referenced_blobs(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=4)
    content = b'abcd'
    store.capacity.reserve(hashlib.sha256(content).hexdigest(), 4)
    reopened = ImmutableHarnessArtifactStore(tmp_path, max_bytes=4)
    with pytest.raises(HarnessArtifactCapacityError):
        reopened.put_text('other')
    artifact = reopened.put_bytes(content, media_type='text/plain')
    assert reopened.read(artifact) == content
    assert reopened.capacity.status()['reserved_files'] == 1


def test_legacy_blobs_over_new_budget_remain_readable_and_are_charged(tmp_path):
    content = b'legacy'
    digest = hashlib.sha256(content).hexdigest()
    directory = tmp_path/'blobs'/'sha256'/digest[:2]
    directory.mkdir(parents=True)
    (directory/digest).write_bytes(content)
    store = ImmutableHarnessArtifactStore(tmp_path, max_bytes=1)
    artifact = store.put_bytes(content, media_type='text/plain')
    assert store.capacity.status()['reserved_bytes'] == len(content)
    assert store.read(artifact) == content
    with pytest.raises(HarnessArtifactCapacityError):
        store.put_text('new')


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_publication_io_failure_cleans_its_temporary_file_and_keeps_reservation(tmp_path, monkeypatch):
    import agent_rocko.harness_artifacts as module
    store = ImmutableHarnessArtifactStore(tmp_path)
    def fail(_):
        raise OSError('fixture sync failure')
    monkeypatch.setattr(module.os, 'fsync', fail)
    with pytest.raises(OSError, match='sync failure'):
        store.put_text('pending')
    assert not list(store.blob_root.glob('*/*'))
    assert store.capacity.status()['reserved_bytes'] == 7


def test_verified_archive_search_is_paged_and_read_only_at_supported_capsule_limit(tmp_path, capsys):
    store = ImmutableHarnessArtifactStore(tmp_path/'archive')
    archive = AgentGraphArchive(store)
    snapshot = graph(2048, 'Retained task 雪')
    reference = archive.save(snapshot)
    readonly = AgentGraphArchive(ImmutableHarnessArtifactStore(store.root, read_only=True))
    first = readonly.search(reference, query='雪', limit=100)
    assert len(first['capsules']) == 100 and first['has_more']
    second = readonly.search(reference, query='雪', after_id=first['next_cursor'], limit=100)
    with pytest.raises(ValueError, match='budget'):
        readonly.search(reference, max_bytes=reference.size_bytes)
    assert not {c['capsule_id'] for c in first['capsules']} & {c['capsule_id'] for c in second['capsules']}
    ref = tmp_path/'reference.json'
    ref.write_text(json.dumps(reference.as_dict()), encoding='utf-8')
    before = {p.relative_to(store.root): p.stat().st_mtime_ns for p in store.root.rglob('*')}
    assert main(['search', '--archive-root', str(store.root), '--input', str(ref), '--query', '雪', '--limit', '3']) == 0
    assert len(json.loads(capsys.readouterr().out)['capsules']) == 3
    assert {p.relative_to(store.root): p.stat().st_mtime_ns for p in store.root.rglob('*')} == before
    with pytest.raises(ValueError, match='read-only'):
        readonly.artifacts.put_text('denied')


def test_graph_capacity_rejects_new_writes_before_commit_and_keeps_idempotency(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    monkeypatch.setattr(graph_module, 'MAX_AGENT_GRAPH_STREAM_EVENTS', 2)
    assert authority.retention_status()['pressure'] == 'exhausted'
    child = next(c for c in snapshot.capsules if c.capsule_id == 'child-1')
    assert authority.create_capsule(child, expected_graph_revision=1, command_id='create-child').snapshot == snapshot
    with pytest.raises(DurableAgentGraphConflict, match='capacity'):
        authority.transition_capsule('child-1', 'paused', expected_graph_revision=2,
            expected_capsule_revision=0, observed_at_ns=3_000_000_000, command_id='pause')
    assert authority.snapshot() == snapshot
    assert _authority(tmp_path).snapshot() == snapshot


def test_graph_capsule_pressure_warns_before_rejecting_creation(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    snapshot = _root_and_child(authority).snapshot
    monkeypatch.setattr(graph_module, 'MAX_AGENT_GRAPH_CAPSULES', 2)
    child = next(c for c in snapshot.capsules if c.capsule_id == 'child-1')
    with pytest.raises(DurableAgentGraphConflict, match='capsule capacity'):
        authority.create_capsule(replace(child, capsule_id='new-child'),
            expected_graph_revision=2, command_id='new-child')
    monkeypatch.setattr(graph_module, 'MAX_AGENT_GRAPH_CAPSULES', 5)
    authority.transition_capsule('child-1', 'paused', expected_graph_revision=2,
        expected_capsule_revision=0, observed_at_ns=3_000_000_000, command_id='pause')
    authority.transition_capsule('child-1', 'active', expected_graph_revision=3,
        expected_capsule_revision=1, observed_at_ns=4_000_000_000, command_id='resume')
    monkeypatch.setattr(graph_module, 'MAX_AGENT_GRAPH_STREAM_EVENTS', 5)
    assert authority.retention_status()['pressure'] == 'warning'


def test_storage_read_requires_master_visibility_and_changes_no_graph_state(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from tests.foundation.test_orchestrator_fabric import _fabric
    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    before = fabric.agent_graph.snapshot()
    def read(principal):
        return registry.invoke('orchestrators.read', ApplicationServiceContext('storage-' + principal,
            ApplicationPrincipal.internal(principal, ('orchestrators:read',))), {'action': 'storage'})
    assert read('stranger').status == 403
    response = read('user')
    assert response.status == 200
    assert response.result['graph']['capsules'] == len(before.capsules)
    assert response.result['artifacts']['automatic_deletion'] is False
    assert fabric.agent_graph.snapshot() == before


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_blob_prefix_replacement_cannot_publish_outside_store(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path/'artifacts')
    outside = tmp_path/'outside'
    outside.mkdir()
    prefix = hashlib.sha256(b'test').hexdigest()[:2]
    try:
        (store.blob_root/prefix).symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('symlink creation unavailable')
    with pytest.raises(ValueError, match='prefix'):
        store.put_text('test')
    assert not list(outside.iterdir())
