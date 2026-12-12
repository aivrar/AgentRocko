"""Publication identity, crash recovery and rollback must preserve user code."""
import json
from pathlib import Path

import pytest

from agent_rocko import comfy_extension_publication as publication
from agent_rocko.comfy_extensions import ComfyExtensionError
from agent_rocko.comfy_extension_acquisition import acquire_source
from .test_comfy_extension_acquisition import archive, Response


def prepared(root, text='VALUE = 1', requirements='packaging>=20\n'):
    root.mkdir()
    data = archive({'repo/__init__.py': text, 'repo/requirements.txt': requirements})
    value = acquire_source('https://github.com/example/nodes', 'a'*40, root,
                           opener=lambda url, **_: (Response(data), url))
    return value, root/'source'


def apply(service, result, source, *, name='Example', enabled=False):
    review = service.review(result, source, name, enabled=enabled)
    return service.apply(result, source, name, enabled=enabled, expected_sha256=review['review_sha256'], confirmed=True)


def test_install_update_rollback_and_discard_preserve_current_and_previous_code(tmp_path):
    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    first, source = prepared(tmp_path/'first')
    installed = apply(service, first, source)
    path = tmp_path/'state/custom_nodes/Example.disabled/__init__.py'
    assert path.read_text() == 'VALUE = 1' and source.exists()
    second, newer = prepared(tmp_path/'second', 'VALUE = 2')
    changed = apply(service, second, newer)
    assert path.read_text() == 'VALUE = 2'
    with pytest.raises(ComfyExtensionError, match='later publication'):
        service.rollback_review(installed['transaction_id'])
    # Runtime-created files are preserved in the displaced copy, not silently
    # deleted and not mistaken for a changed retained previous version.
    (path.parent/'runtime-cache').write_text('keep this')
    review = service.rollback_review(changed['transaction_id'])
    service.rollback(changed['transaction_id'], expected_sha256=review['review_sha256'], confirmed=True)
    assert path.read_text() == 'VALUE = 1'
    assert (service._folder(changed['transaction_id'])/'rolled_forward/runtime-cache').read_text() == 'keep this'
    removal = service.discard_review(changed['transaction_id'])
    service.discard(changed['transaction_id'], expected_sha256=removal['review_sha256'], confirmed=True)
    assert path.read_text() == 'VALUE = 1'
    review = service.rollback_review(installed['transaction_id'])
    service.rollback(installed['transaction_id'], expected_sha256=review['review_sha256'], confirmed=True)
    assert not path.exists() and service._installed('Example') is None


def test_review_rejects_changed_source_target_and_unsatisfied_dependencies(tmp_path):
    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    result, source = prepared(tmp_path/'first')
    review = service.review(result, source, 'Example')
    (source/'__init__.py').write_text('changed')
    with pytest.raises(ComfyExtensionError, match='source changed'):
        service.apply(result, source, 'Example', enabled=False, expected_sha256=review['review_sha256'], confirmed=True)
    missing, other = prepared(tmp_path/'missing', requirements='rocko-missing-fixture-dependency==1\n')
    blocked = service.review(missing, other, 'Missing')
    assert not blocked['can_apply']
    with pytest.raises(ComfyExtensionError, match='qualified environment'):
        service.apply(missing, other, 'Missing', enabled=False, expected_sha256=blocked['review_sha256'], confirmed=True)
    assert not (service.inventory.root/'Missing.disabled').exists()
    result, source = prepared(tmp_path/'third')
    review = service.review(result, source, 'Example')
    (service.inventory.root/'Example.disabled').mkdir()
    (service.inventory.root/'Example.disabled/__init__.py').write_text('existing')
    with pytest.raises(ComfyExtensionError, match='Review again'):
        service.apply(result, source, 'Example', enabled=False, expected_sha256=review['review_sha256'], confirmed=True)
    assert (service.inventory.root/'Example.disabled/__init__.py').read_text() == 'existing'


def test_installed_provenance_survives_snapshot_cleanup_and_corruption_isolated(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory

    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    result, source = prepared(tmp_path/'prepared')
    installed = apply(service, result, source, name='Custom-name')
    component = service.installed_identity('Custom-name.disabled')
    assert component['repository'] == result['repository'] and component['commit'] == result['commit']
    removal = service.discard_review(installed['transaction_id'])
    service.discard(installed['transaction_id'], expected_sha256=removal['review_sha256'], confirmed=True)
    assert service.history()['transactions'] == []
    assert service.installed_identity('Custom-name.disabled') == component
    assert service.installed_identity('loose.py') is None
    directory = SimpleNamespace(state_root=tmp_path/'state', source_root=tmp_path/'bundled',
                                extension_publication=service, optional_releases=None)
    rows = ComfySupervisorDirectory.extension_inventory(directory)['extensions']
    assert rows[0]['component'] == component
    receipt = service.receipts/'Custom-name.json'
    # Even syntactically valid, tampered provenance must not drive an update.
    receipt.write_text(json.dumps({**component, 'commit': 'b'*40}))
    with pytest.raises(ComfyExtensionError, match='identity is invalid'):
        service.review(result, source, 'Custom-name')
    rows = ComfySupervisorDirectory.extension_inventory(directory)['extensions']
    assert rows[0]['component'] is None and 'unreadable' in rows[0]['component_error']
    assert rows[0]['can_toggle']  # Inventory and safe existing controls remain usable.


@pytest.mark.parametrize('crash', [False, True])
def test_failed_second_rename_restores_previous_or_blocks_start_until_recovery(tmp_path, monkeypatch, crash):
    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    original, original_source = prepared(tmp_path/'first')
    apply(service, original, original_source)
    newer, source = prepared(tmp_path/'second', 'VALUE = 2')
    real_rename = publication.os.rename
    def fail_new(src, dst):
        if Path(src).name == 'new':
            if crash:
                raise KeyboardInterrupt('simulated process death')
            raise OSError('simulated rename failure')
        return real_rename(src, dst)
    with monkeypatch.context() as patch:
        patch.setattr(publication.os, 'rename', fail_new)
        with pytest.raises(KeyboardInterrupt if crash else OSError):
            apply(service, newer, source)
    if crash:
        with pytest.raises(ComfyExtensionError, match='Recover'):
            service.assert_ready()
        service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
        assert service.recover(confirmed=True)['previous_state_restored']
    service.assert_ready()
    assert (service.inventory.root/'Example.disabled/__init__.py').read_text() == 'VALUE = 1'
    assert source.exists()


def test_rollback_crash_resumes_and_partial_snapshot_deletion_keeps_its_journal(tmp_path, monkeypatch):
    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    first, source = prepared(tmp_path/'first')
    apply(service, first, source)
    second, source = prepared(tmp_path/'second', 'VALUE = 2')
    installed = apply(service, second, source)
    transaction_id = installed['transaction_id']
    review = service.rollback_review(transaction_id)
    real_rename = publication.os.rename
    def fail_restore(src, dst):
        if Path(src).name == 'previous':
            raise KeyboardInterrupt('simulated rollback crash')
        return real_rename(src, dst)
    with monkeypatch.context() as patch:
        patch.setattr(publication.os, 'rename', fail_restore)
        with pytest.raises(KeyboardInterrupt):
            service.rollback(transaction_id, expected_sha256=review['review_sha256'], confirmed=True)
    assert service.recover(confirmed=True)['previous_state_restored']
    assert (service.inventory.root/'Example.disabled/__init__.py').read_text() == 'VALUE = 1'
    review = service.discard_review(transaction_id)
    def partial(path):
        (path/'rolled_forward/__init__.py').unlink()
        raise OSError('interrupted deletion')
    with monkeypatch.context() as patch:
        patch.setattr(publication.shutil, 'rmtree', partial)
        with pytest.raises(OSError):
            service.discard(transaction_id, expected_sha256=review['review_sha256'], confirmed=True)
    assert service._load(transaction_id)['phase'] == 'rolled_back'
    changed = service.discard_review(transaction_id)
    assert changed['review_sha256'] != review['review_sha256']
    service.discard(transaction_id, expected_sha256=changed['review_sha256'], confirmed=True)
    assert (service.inventory.root/'Example.disabled/__init__.py').read_text() == 'VALUE = 1'


def test_protected_names_capacity_and_changed_backup_are_refused(tmp_path, monkeypatch):
    service = publication.ComfyExtensionPublication(tmp_path/'state', tmp_path/'bundled')
    result, source = prepared(tmp_path/'source')
    for name in ('omni_bridge', 'CON', '../escape', 'Name.disabled'):
        with pytest.raises(ComfyExtensionError):
            service.review(result, source, name)
    first = apply(service, result, source)
    monkeypatch.setattr(publication, 'MAX_TRANSACTIONS', 1)
    result2, source2 = prepared(tmp_path/'second', 'VALUE = 2')
    with pytest.raises(ComfyExtensionError, match='history is full'):
        apply(service, result2, source2)
    discard = service.discard_review(first['transaction_id'])
    service.discard(first['transaction_id'], expected_sha256=discard['review_sha256'], confirmed=True)
    second = apply(service, result2, source2)
    (service._folder(second['transaction_id'])/'previous/__init__.py').write_text('changed backup')
    with pytest.raises(ComfyExtensionError, match='retained previous'):
        service.rollback_review(second['transaction_id'])
    assert json.loads((service.receipts/'Example.json').read_text())['component_id'] == second['component']['component_id']


def test_service_publication_reservation_and_pending_start_guard(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_extensions import ComfyExtensionInventory
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from .test_comfy_extension_jobs import service, submit, wait
    from .test_comfy_extensions import _directory

    directory, lifecycle = _directory(tmp_path, ComfyExtensionInventory(tmp_path/'state', tmp_path/'bundled'))
    jobs = directory.extension_jobs = service(tmp_path)
    try:
        done = wait(jobs, submit(jobs)['operation_id'])
        with jobs.reserve(done['operation_id']):
            assert jobs.status(done['operation_id'])['in_use']
            with pytest.raises(ComfyExtensionError, match='Stop the owned'):
                jobs.remove(done['operation_id'], removal_token=done['removal_token'])
        runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),
            ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
        context = ApplicationServiceContext('publication-check', ApplicationPrincipal.internal('tester', ('comfy:manage',)))
        payload = {'action': 'extension_install_review', 'operation_id': done['operation_id'], 'name': 'Example', 'enabled': False}
        review = registry.invoke('comfy.manage', context, payload)
        assert review.ok and review.result['can_apply'], review.as_dict()
        applied = registry.invoke('comfy.manage', context, {**payload, 'action': 'extension_install',
            'expected_sha256': review.result['review_sha256'], 'confirmed': True})
        assert applied.ok, applied.as_dict()
        assert not jobs.status(done['operation_id'])['in_use']
        history = registry.invoke('comfy.manage', context, {'action': 'extension_publications'})
        assert history.ok and len(history.result['transactions']) == 1
        # An interrupted publication prevents startup before configuration or
        # worker creation, and blocks unrelated extension mutations.
        directory.extension_publication.pending.write_text(json.dumps({'transaction_id': applied.result['transaction_id']}))
        with pytest.raises(ComfyExtensionError, match='Recover'):
            directory.start(None)
        with pytest.raises(ComfyExtensionError, match='Recover'):
            with directory.extension_change():
                pytest.fail('must not enter a mutation with pending recovery')
        recovered = registry.invoke('comfy.manage', context, {'action': 'extension_recover',
            'transaction_id': applied.result['transaction_id'], 'confirmed': True})
        assert recovered.ok and recovered.result['previous_state_restored'], recovered.as_dict()
    finally:
        assert jobs.close()
