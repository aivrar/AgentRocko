import json
import threading

import pytest

from agent_rocko.comfy_extension_catalog import ComfyCatalogError, ComfyExtensionCatalog, FILES


def source():
    return {
        FILES[0]: json.dumps({'custom_nodes': [
            {'id': 'example', 'title': '<b>Example</b>', 'files': ['https://github.com/Example/Nodes.git'], 'install_type': 'git-clone'},
            {'title': 'Duplicate', 'files': ['https://github.com/example/nodes']},
            {'title': 'Unsafe URL', 'files': ['javascript:alert(1)']},
        ]}).encode(),
        FILES[1]: json.dumps({'https://github.com/Example/Nodes': [['ExampleNode', 'ExactCase'], {}]}).encode(),
    }


def test_lazy_snapshot_exact_node_mapping_and_detached_results():
    raw, calls = source(), []
    def fetch(name, **_):
        calls.append(name)
        return raw[name]
    catalog = ComfyExtensionCatalog(fetch=fetch)
    assert calls == []
    result = catalog.search('ExampleNode', node_class='ExampleNode')
    assert result['total_matches'] == 1 and result['skipped_entries'] == 2
    assert not result['entries'][0]['installation_available']
    assert not result['effects']['installs_code']
    assert result['entries'][0]['repository'] == 'https://github.com/Example/Nodes'
    result['entries'][0]['provided_nodes'].clear()
    result['source_sha256'].clear()
    again = catalog.search('Example')
    assert again['entries'][0]['provided_nodes'] == ['ExampleNode', 'ExactCase']
    assert again['source_sha256']
    assert not catalog.search('exampleNode', node_class='exampleNode')['entries']
    assert calls == list(FILES)
    original = again['catalog_revision']
    raw[FILES[1]] = json.dumps({'https://github.com/Example/Nodes': [['OtherNode'], {}]}).encode()
    assert catalog.search('OtherNode', refresh=True)['catalog_revision'] != original


def test_stale_snapshot_cooldown_and_recovery_are_truthful():
    raw, now, broken, calls = source(), [100.0], [False], []
    def fetch(name, **_):
        calls.append(name)
        if broken[0]:
            raise OSError('private transport detail')
        return raw[name]
    catalog = ComfyExtensionCatalog(fetch=fetch, clock=lambda: now[0])
    first = catalog.search('Example')
    broken[0] = True
    stale = catalog.search('Example', refresh=True)
    assert stale['stale'] and stale['warning'] == 'Extension catalog could not be reached'
    assert stale['catalog_revision'] == first['catalog_revision']
    count = len(calls)
    assert catalog.search('Example')['stale']
    assert len(calls) == count
    now[0] += 31
    broken[0] = False
    assert not catalog.search('Example')['stale']
    assert len(calls) == count + 2


def test_concurrent_refresh_does_not_duplicate_network_work():
    raw, entered, finish, errors = source(), threading.Event(), threading.Event(), []
    def fetch(name, **_):
        entered.set()
        assert finish.wait(3)
        return raw[name]
    catalog = ComfyExtensionCatalog(fetch=fetch)
    def search():
        try:
            catalog.search('Example')
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=search)
    thread.start()
    try:
        assert entered.wait(3)
        with pytest.raises(ComfyCatalogError, match='in progress'):
            catalog.search('Example')
    finally:
        finish.set()
        thread.join(3)
    assert not thread.is_alive() and not errors


def test_cancelled_refresh_preserves_previous_snapshot_and_unlocks():
    raw = source()
    catalog = ComfyExtensionCatalog(fetch=lambda name, **_: raw[name])
    first = catalog.search('Example')
    def cancel():
        raise RuntimeError('request cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        catalog.search('Example', refresh=True, check_active=cancel)
    assert catalog.search('Example')['catalog_revision'] == first['catalog_revision']


def test_catalog_limits_and_invalid_shape_fail_before_publication(monkeypatch):
    raw = source()
    catalog = ComfyExtensionCatalog(fetch=lambda name, **_: raw[name])
    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.comfy_extension_catalog.MAX_BYTES', 8)
        with pytest.raises(ComfyCatalogError, match='byte limit'):
            catalog.search('Example')
    raw[FILES[1]] = b'[]'
    catalog = ComfyExtensionCatalog(fetch=lambda name, **_: raw[name])
    with pytest.raises(ComfyCatalogError, match='structure'):
        catalog.search('Example')
    assert catalog._value is None


def test_fixed_source_transport_enforces_size_and_closes_connection(monkeypatch):
    import agent_rocko.comfy_extension_catalog as module
    class Response:
        status = 200
        def getheader(self, name):
            return str(module.MAX_BYTES + 1) if name == 'Content-Length' else None
    class Connection:
        def __init__(self, *args, **kwargs):
            self.closed = False
            created.append(self)
        def request(self, *args, **kwargs):
            assert args[1].endswith('/custom-node-list.json')
        def getresponse(self):
            return Response()
        def close(self):
            self.closed = True
    created = []
    monkeypatch.setattr(module, '_public_https_url', lambda url: ('1.1.1.1',))
    monkeypatch.setattr(module, '_PinnedHttpsConnection', Connection)
    with pytest.raises(ComfyCatalogError, match='byte limit'):
        module._fetch(FILES[0], check_active=lambda: None, deadline=module.time.monotonic()+25)
    assert created[0].closed


def test_catalog_is_reachable_through_scoped_application_service(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_extensions import ComfyExtensionInventory
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from .test_comfy_extensions import _directory

    directory, lifecycle = _directory(tmp_path, ComfyExtensionInventory(tmp_path/'state', tmp_path/'source'))
    raw = source()
    directory.extension_catalog = ComfyExtensionCatalog(fetch=lambda name, **_: raw[name])
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'), ProductArtifactStore(tmp_path/'artifacts'), PrivateWorkerComfyInstanceProvider(lifecycle))
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
    payload = {'action': 'extension_search', 'query': 'ExactCase', 'node_class': 'ExactCase'}
    context = ApplicationServiceContext('catalog', ApplicationPrincipal.internal('tester', ()))
    assert not registry.invoke('comfy.manage', context, payload).ok
    context = ApplicationServiceContext('catalog', ApplicationPrincipal.internal('tester', ('comfy:manage',)))
    result = registry.invoke('comfy.manage', context, payload)
    assert result.ok and result.result['entries'][0]['declared_node_match']


def test_node_mapping_matches_reference_and_secondary_file_aliases():
    raw = source()
    raw[FILES[0]] = json.dumps({'custom_nodes': [{'title': 'Multiple repos',
        'files': ['https://github.com/Example/Main', 'https://github.com/Example/Nodes'],
        'reference': 'https://github.com/Example/Reference'}]}).encode()
    raw[FILES[1]] = json.dumps({'https://github.com/Example/Nodes': [['SecondaryNode'], {}],
        'https://github.com/Example/Reference': [['ReferenceNode'], {}]}).encode()
    catalog = ComfyExtensionCatalog(fetch=lambda name, **_: raw[name])
    for name in ['SecondaryNode', 'ReferenceNode']:
        result = catalog.search(name, node_class=name)
        assert result['entries'][0]['repository'] == 'https://github.com/Example/Main'
        assert result['entries'][0]['provided_node_count'] == 2
