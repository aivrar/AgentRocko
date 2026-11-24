import json
from dataclasses import replace

import pytest

from agent_rocko.agent_graph_archive import (
    AgentGraphArchive, ARCHIVE_MEDIA_TYPE, main,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from tests.foundation.test_agent_graph_streaming import graph, canonical


@pytest.mark.parametrize('count,objective', [(0, ''), (3, '雪\n"'), (128, 'x'*16384)])
def test_archive_restores_exact_graph_above_document_limit(tmp_path, count, objective):
    archive = AgentGraphArchive(ImmutableHarnessArtifactStore(tmp_path/'archive'))
    snapshot = graph(count, objective)
    reference = archive.save(snapshot)
    assert archive.save(snapshot) == reference
    assert archive.load(reference) == snapshot
    assert archive.load(reference).sha256() == snapshot.sha256()


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_page_corruption_cannot_be_restored(tmp_path):
    archive = AgentGraphArchive(ImmutableHarnessArtifactStore(tmp_path/'archive'))
    reference = archive.save(graph(2, 'private history'))
    manifest = json.loads(archive.artifacts.read(reference))
    page = archive.artifacts.root / manifest['pages'][0]['relative_path']
    raw = page.read_bytes()
    page.write_bytes(b'!' + raw[1:])
    with pytest.raises(ValueError, match='hash failed'):
        archive.load(reference)


@pytest.mark.parametrize('field,value', [
    ('schema_version', True), ('schema_version', 2), ('snapshot_bytes', -1),
    ('graph_sha256', '0'*64), ('revision', 7), ('revision', False),
    ('pages', []),
])
def test_manifest_mismatch_is_rejected(tmp_path, field, value):
    archive = AgentGraphArchive(ImmutableHarnessArtifactStore(tmp_path/'archive'))
    reference = archive.save(graph(2, 'history'))
    manifest = json.loads(archive.artifacts.read(reference))
    manifest[field] = value
    altered = archive.artifacts.put_bytes(json.dumps(manifest).encode(), media_type=ARCHIVE_MEDIA_TYPE)
    with pytest.raises(ValueError):
        archive.load(altered)


def test_budget_applies_to_save_and_restore_including_manifest(tmp_path):
    archive = AgentGraphArchive(ImmutableHarnessArtifactStore(tmp_path/'archive'))
    snapshot = graph(2, 'history')
    with pytest.raises(ValueError, match='budget'):
        archive.save(snapshot, max_bytes=1)
    reference = archive.save(snapshot)
    with pytest.raises(ValueError):
        archive.load(reference, max_bytes=reference.size_bytes)
    with pytest.raises(ValueError):
        archive.load(replace(reference, relative_path='../escape'))


def test_offline_commands_restore_data_without_overwriting_files(tmp_path, capsys):
    source, reference, restored = (tmp_path/name for name in ('source.json', 'ref.json', 'restored.json'))
    snapshot = graph(128, 'x'*16384)
    source.write_bytes(canonical(snapshot))
    root = tmp_path/'archive'
    common = ['--archive-root', str(root)]
    assert main(['save', *common, '--input', str(source), '--output', str(reference)]) == 0
    assert main(['verify', *common, '--input', str(reference)]) == 0
    assert main(['restore', *common, '--input', str(reference), '--output', str(restored)]) == 0
    assert restored.read_bytes() == source.read_bytes()
    results = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(results) == 3 and all(row['work_started'] is False for row in results)
    with pytest.raises(SystemExit) as error:
        main(['restore', *common, '--input', str(reference), '--output', str(restored)])
    assert error.value.code == 2
    assert restored.read_bytes() == source.read_bytes()


def test_live_archive_action_respects_visibility_and_leaves_authority_unchanged(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    )
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.harness_artifacts import ImmutableHarnessArtifact
    from tests.foundation.test_orchestrator_fabric import _fabric

    fabric = _fabric(tmp_path)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    before = fabric.agent_graph.snapshot()
    assert fabric.snapshot(view='directory', principal_id='user')['full_content_visible'] is True
    assert fabric.snapshot(view='directory', principal_id='stranger')['full_content_visible'] is False
    denied = registry.invoke('orchestrators.manage', ApplicationServiceContext('denied',
        ApplicationPrincipal.internal('stranger', ('orchestrators:manage',))), {'action': 'archive_graph'})
    assert denied.status == 403
    context = ApplicationServiceContext('archive', ApplicationPrincipal.internal('user', ('orchestrators:manage',)))
    result = registry.invoke('orchestrators.manage', context, {'action': 'archive_graph'})
    assert result.status == 200
    reference = ImmutableHarnessArtifact(**result.result['archive'])
    assert AgentGraphArchive(fabric.artifact_store).load(reference) == before
    assert fabric.agent_graph.snapshot() == before
    assert result.result['work_started'] is False
    assert result.result['operational_restore_supported'] is False


def test_interrupted_save_never_publishes_a_partial_manifest_and_can_retry(tmp_path, monkeypatch):
    archive = AgentGraphArchive(ImmutableHarnessArtifactStore(tmp_path/'archive'))
    snapshot = graph(128, 'x'*16384)
    written = []
    original = archive.artifacts.put_bytes
    def write(*args, **kwargs):
        result = original(*args, **kwargs)
        written.append(result)
        return result
    monkeypatch.setattr(archive.artifacts, 'put_bytes', write)
    def check_active():
        if written:
            raise InterruptedError('cancelled during save')
    with pytest.raises(InterruptedError):
        archive.save(snapshot, check_active=check_active)
    assert written and all(ref.media_type != ARCHIVE_MEDIA_TYPE for ref in written)
    assert archive.load(archive.save(snapshot)) == snapshot
