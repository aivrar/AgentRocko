"""A discoverable local status example must drive the real no-effect handler."""
from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.model_hub import ModelHubDownloadManager
from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings
from .test_api_contracts import _context


def test_download_status_example_is_discoverable_and_uses_only_saved_activity(tmp_path, monkeypatch):
    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    found = registry.invoke('contracts.read', _context('contracts:read'),
        {'action':'examples', 'capability_id':'models.hub.read', 'example_action':'downloads'})
    assert found.ok and len(found.result['examples']) == 1
    example = found.result['examples'][0]
    assert example['id'] == 'model-hub-download-status'
    manager = ModelHubDownloadManager(tmp_path / 'hub')
    def no_effect(*args, **kwargs):
        raise AssertionError('A saved transfer read must never contact HF or start a transfer')
    from agent_rocko import model_hub
    monkeypatch.setattr(model_hub, '_read_json', no_effect)
    monkeypatch.setattr(manager, 'start', no_effect)
    bindings = build_model_hub_application_service_bindings(manager)
    hub = build_application_service_registry(bindings)
    result = hub.invoke('models.hub.read', _context('models:manage'), dict(example['payload']))
    assert result.ok, result.as_dict()
    assert result.result['active'] == 0 and result.result['queue_depth'] == 0
    assert not result.result['downloads']
    assert manager.inventory()['returned'] == 0
    manager.shutdown()


def test_inventory_example_finds_completed_files_after_manager_restart(tmp_path, monkeypatch):
    from hashlib import sha256
    from agent_rocko import model_hub

    registry = build_application_service_registry((build_api_contract_application_service_binding(),))
    found = registry.invoke('contracts.read', _context('contracts:read'),
        {'action': 'examples', 'capability_id': 'models.hub.read', 'example_action': 'inventory'})
    assert found.ok and len(found.result['examples']) == 1
    example = found.result['examples'][0]
    assert example['id'] == 'model-hub-local-inventory'
    root = tmp_path / 'hub'
    manager = ModelHubDownloadManager(root)
    revision = 'a' * 40
    destination = root / 'models--Qwen--small-test' / 'snapshots' / revision / 'model.safetensors'
    destination.parent.mkdir(parents=True)
    data = b'completed test file'
    destination.write_bytes(data)
    digest = sha256(data).hexdigest()
    binding = {'kind': 'huggingface_file', 'repository_id': 'Qwen/small-test',
               'revision': revision, 'filename': destination.name, 'sha256': digest}
    manager._write_file_receipt(dict(binding, destination=destination,
                                     bytes_downloaded=len(data), binding=binding))
    manager.shutdown()

    def no_effect(*args, **kwargs):
        raise AssertionError('Inventory must not contact HF or start a transfer')

    monkeypatch.setattr(model_hub, '_read_json', no_effect)
    restored = ModelHubDownloadManager(root)
    monkeypatch.setattr(restored, 'start', no_effect)
    hub = build_application_service_registry(build_model_hub_application_service_bindings(restored))
    try:
        assert restored.downloads()['returned'] == 0
        result = hub.invoke('models.hub.read', _context('models:manage'), dict(example['payload']))
        assert result.ok, result.as_dict()
        assert result.result['returned'] == 1 and not result.result['has_more']
        assert result.result['models'][0]['binding'] == binding
        destination.unlink()
        missing = hub.invoke('models.hub.read', _context('models:manage'), dict(example['payload']))
        assert missing.ok and missing.result['returned'] == 0
    finally:
        restored.shutdown()
