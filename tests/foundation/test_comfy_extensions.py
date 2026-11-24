from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_extensions import ComfyExtensionInventory, ComfyExtensionError
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory, ComfySupervisorError
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_comfy_private_supervisor import _authorities, _supervisor


@pytest.fixture
def inventory(tmp_path):
    value = ComfyExtensionInventory(tmp_path / 'state', tmp_path / 'source')
    node = value.root / 'Test-nodes'
    node.mkdir(parents=True)
    (node / '__init__.py').write_text('raise RuntimeError("must never import during review")\n')
    (node / 'empty').mkdir()
    return value


def test_review_toggle_restore_are_portable_and_do_not_execute_code(inventory):
    before = (inventory.root / 'Test-nodes' / '__init__.py').read_bytes()
    rows = inventory.inventory()['extensions']
    assert rows[0]['can_toggle'] and rows[0]['enabled']
    plan = inventory.review('Test-nodes', False)
    assert plan['entry_count'] == 3 and not plan['runs_extension_code']
    assert (inventory.root / 'Test-nodes').exists()
    inventory.apply('Test-nodes', False, expected_sha256=plan['review_sha256'], confirmed=True)
    reopened = ComfyExtensionInventory(inventory.root.parent, inventory.source_root.parent)
    assert not reopened.inventory()['extensions'][0]['enabled']
    plan = reopened.review('Test-nodes.disabled', True)
    reopened.apply(plan['name'], True, expected_sha256=plan['review_sha256'], confirmed=True)
    assert (inventory.root / 'Test-nodes' / '__init__.py').read_bytes() == before


def test_stale_review_collision_cancel_and_limits_preserve_extension(inventory, monkeypatch):
    plan = inventory.review('Test-nodes', False)
    (inventory.root / 'Test-nodes' / '__init__.py').write_text('changed')
    with pytest.raises(ComfyExtensionError, match='changed'):
        inventory.apply('Test-nodes', False, expected_sha256=plan['review_sha256'], confirmed=True)
    (inventory.root / 'Test-nodes.disabled').mkdir()
    with pytest.raises(ComfyExtensionError, match='occupies'):
        inventory.review('Test-nodes', False)
    (inventory.root / 'Test-nodes.disabled').rmdir()
    def cancel():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        inventory.review('Test-nodes', False, check_active=cancel)
    monkeypatch.setattr('agent_rocko.comfy_extensions.MAX_REVIEW_BYTES', 2)
    with pytest.raises(ComfyExtensionError, match='byte limit'):
        inventory.review('Test-nodes', False)
    assert (inventory.root / 'Test-nodes').exists()
    assert not (inventory.root / 'Test-nodes.disabled').exists()


def test_bundled_nodes_and_required_bridge_cannot_be_mutated(inventory):
    inventory.source_root.mkdir(parents=True)
    (inventory.source_root / 'Bundled.py').write_text('pass')
    (inventory.root / 'omni_bridge').mkdir()
    rows = {row['name']: row for row in inventory.inventory()['extensions']}
    assert not rows['Bundled.py']['can_toggle']
    assert not rows['omni_bridge']['can_toggle']
    with pytest.raises(ComfyExtensionError, match='required'):
        inventory.review('omni_bridge', False)
    with pytest.raises(ComfyExtensionError):
        inventory.review('../../source/custom_nodes/Bundled.py', False)
    with pytest.raises(ComfyExtensionError, match='Confirm'):
        inventory.apply('Test-nodes', False, expected_sha256='a' * 64, confirmed=False)
    with pytest.raises(ComfyExtensionError, match='unavailable'):
        inventory.review('missing.py', False)


def test_links_are_reported_and_rejected_without_following(inventory, tmp_path):
    outside = tmp_path / 'outside.py'
    outside.write_text('pass')
    link = inventory.root / 'linked.py'
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip('Symlinks unavailable for this account')
    row = next(row for row in inventory.inventory()['extensions'] if row['name'] == 'linked.py')
    assert not row['can_toggle'] and row['reason']
    with pytest.raises(ComfyExtensionError, match='links'):
        inventory.review('linked.py', False)
    assert outside.read_text() == 'pass'


def _directory(tmp_path, inventory):
    containment, lifecycle = _authorities(tmp_path)
    directory = ComfySupervisorDirectory(source_root=inventory.source_root.parent,
        state_root=inventory.root.parent, cache_root=tmp_path/'cache', log_root=tmp_path/'logs',
        containment=containment, lifecycle=lifecycle, require_linux=False)
    return directory, lifecycle


def test_mutation_gate_excludes_start_and_releases_on_failure(inventory, tmp_path, monkeypatch):
    directory, lifecycle = _directory(tmp_path, inventory)
    with directory.extension_change():
        # Check happens before configuration validation/publication.
        with pytest.raises(ComfySupervisorError, match='Wait'):
            directory.start(None)
        with pytest.raises(ComfySupervisorError, match='Stop all'):
            with directory.extension_change():
                pytest.fail('concurrent mutation admitted')
        assert directory.status() == ()
    with pytest.raises(RuntimeError):
        with directory.extension_change():
            raise RuntimeError('cancelled')
    with directory.extension_change():
        pass
    directory._starting = 1
    with pytest.raises(ComfySupervisorError, match='Stop all'):
        with directory.extension_change():
            pytest.fail('mutation during startup admitted')
    directory._starting = 0
    monkeypatch.setattr(lifecycle, 'list', lambda **_: [SimpleNamespace(definition=SimpleNamespace(capability_id='comfy.workflows'))])
    with pytest.raises(ComfySupervisorError, match='Stop all'):
        with directory.extension_change():
            pytest.fail('mutation with live worker admitted')


def test_real_owned_worker_blocks_toggle_until_stopped(tmp_path):
    prototype, containment, lifecycle = _supervisor(tmp_path)
    root = tmp_path / 'state-comfy'
    directory = ComfySupervisorDirectory(source_root=prototype.source_root, state_root=root,
        cache_root=tmp_path/'cache', log_root=tmp_path/'logs', containment=containment,
        lifecycle=lifecycle, require_linux=False)
    node = root / 'custom_nodes' / 'existing.py'
    node.parent.mkdir(parents=True)
    node.write_text('pass')
    plan = directory.review_extension('existing.py', False, check_active=lambda: None)
    try:
        directory.start(prototype.configuration)
        with pytest.raises(ComfySupervisorError, match='Stop all'):
            directory.change_extension('existing.py', False, expected_sha256=plan['review_sha256'], confirmed=True, check_active=lambda: None)
        assert node.exists()
    finally:
        directory.stop_all()
    result = directory.change_extension('existing.py', False, expected_sha256=plan['review_sha256'], confirmed=True, check_active=lambda: None)
    assert result['changed'] and node.with_name('existing.py.disabled').is_file()


def test_public_controls_require_scope_and_exact_review(inventory, tmp_path):
    directory, lifecycle = _directory(tmp_path, inventory)
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),
        ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
    def invoke(payload, scopes=('comfy:manage',)):
        context = ApplicationServiceContext('extensions-request', ApplicationPrincipal.internal('tester', scopes))
        return registry.invoke('comfy.manage', context, payload)
    assert not invoke({'action': 'extensions'}, ()).ok
    assert invoke({'action': 'extensions'}).result['extensions'][0]['can_toggle']
    plan = invoke({'action': 'extension_review', 'name': 'Test-nodes', 'enabled': False}).result
    payload = {'action': 'extension_toggle', 'name': 'Test-nodes', 'enabled': False,
               'expected_sha256': plan['review_sha256'], 'confirmed': False}
    assert not invoke(payload).ok
    assert invoke({**payload, 'confirmed': True}).result['changed']


def test_remove_restore_and_reviewed_delete_preserve_dependencies(inventory):
    before = (inventory.root / 'Test-nodes' / '__init__.py').read_bytes()
    sibling = inventory.root.parent / 'models' / 'weights.bin'
    sibling.parent.mkdir()
    sibling.write_bytes(b'preserve-model')
    def apply(operation):
        plan = inventory.lifecycle_review('Test-nodes', operation)
        return inventory.lifecycle_apply('Test-nodes', operation,
            expected_sha256=plan['review_sha256'], confirmed=True)
    assert apply('remove')['restorable']
    assert not (inventory.root / 'Test-nodes').exists()
    assert inventory.inventory()['removed_extensions'][0]['name'] == 'Test-nodes'
    reopened = ComfyExtensionInventory(inventory.root.parent, inventory.source_root.parent)
    plan = reopened.lifecycle_review('Test-nodes', 'restore')
    reopened.lifecycle_apply('Test-nodes', 'restore', expected_sha256=plan['review_sha256'], confirmed=True)
    assert (inventory.root / 'Test-nodes' / '__init__.py').read_bytes() == before
    apply('remove')
    assert apply('purge')['deletes_files']
    assert not inventory.inventory()['removed_extensions']
    assert sibling.read_bytes() == b'preserve-model'


def test_lifecycle_rejects_stale_collision_protected_and_cancelled_changes(inventory):
    plan = inventory.lifecycle_review('Test-nodes', 'remove')
    original = inventory.root / 'Test-nodes' / '__init__.py'
    original.write_text('changed')
    with pytest.raises(ComfyExtensionError, match='changed'):
        inventory.lifecycle_apply('Test-nodes', 'remove', expected_sha256=plan['review_sha256'], confirmed=True)
    inventory.removed_root.mkdir()
    (inventory.removed_root / 'test-NODES.disabled').mkdir()
    with pytest.raises(ComfyExtensionError, match='occupies'):
        inventory.lifecycle_review('Test-nodes', 'remove')
    for name in ['../Test-nodes', 'omni_bridge', 'omni_bridge.py.disabled']:
        with pytest.raises(ComfyExtensionError):
            inventory.lifecycle_review(name, 'remove')
    def cancelled():
        raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        inventory.lifecycle_review('Test-nodes', 'purge', check_active=cancelled)
    assert original.read_text() == 'changed'


def test_lifecycle_scope_and_running_worker_gate(inventory, tmp_path):
    directory, lifecycle = _directory(tmp_path, inventory)
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),
        ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
    def invoke(payload, scopes=('comfy:manage',)):
        context = ApplicationServiceContext('remove-request', ApplicationPrincipal.internal('tester', scopes))
        return registry.invoke('comfy.manage', context, payload)
    base = {'name': 'Test-nodes', 'operation': 'remove'}
    assert not invoke({'action': 'extension_lifecycle_review', **base}, ()).ok
    plan = invoke({'action': 'extension_lifecycle_review', **base}).result
    command = {'action': 'extension_lifecycle_apply', **base, 'confirmed': True, 'expected_sha256': plan['review_sha256']}
    directory._starting = 1
    try:
        assert not invoke(command).ok
        assert (inventory.root / 'Test-nodes').exists()
    finally:
        directory._starting = 0
    assert not invoke({**command, 'confirmed': False}).ok
    assert invoke(command).ok
    assert (inventory.removed_root / 'Test-nodes').exists()


def test_partial_purge_remains_inspectable_for_new_review(inventory, monkeypatch):
    from pathlib import Path
    plan = inventory.lifecycle_review('Test-nodes', 'remove')
    inventory.lifecycle_apply('Test-nodes', 'remove', expected_sha256=plan['review_sha256'], confirmed=True)
    plan = inventory.lifecycle_review('Test-nodes', 'purge')
    original = Path.rmdir
    def fail_root(path):
        if path.name == 'Test-nodes':
            raise OSError('simulated deletion interruption')
        return original(path)
    with monkeypatch.context() as m:
        m.setattr(Path, 'rmdir', fail_root)
        with pytest.raises(OSError, match='interruption'):
            inventory.lifecycle_apply('Test-nodes', 'purge', expected_sha256=plan['review_sha256'], confirmed=True)
    newer = inventory.lifecycle_review('Test-nodes', 'purge')
    assert newer['review_sha256'] != plan['review_sha256']
    assert inventory.inventory()['removed_extensions'][0]['incomplete_deletion']
    with pytest.raises(ComfyExtensionError, match='incomplete deletion'):
        inventory.lifecycle_review('Test-nodes', 'restore')
    assert not (inventory.root / 'Test-nodes').exists()
    inventory.lifecycle_apply('Test-nodes', 'purge', expected_sha256=newer['review_sha256'], confirmed=True)
    assert not inventory.inventory()['removed_extensions']
