import json

import pytest

from agent_rocko.comfy_extension_catalog import ComfyCatalogError
from agent_rocko.comfy_model_catalog import ComfyModelCatalog


def declarations():
    common = {'name':'Example model','filename':'weights.safetensors','save_path':'checkpoints/SDXL',
              'url':'https://huggingface.co/example/weights/resolve/v2/weights.safetensors'}
    return [common, {**common,'name':'Example direct','url':'https://example.com/weights.safetensors'},
            {**common,'name':'Example archive','filename':'weights.zip'},
            {**common,'save_path':'checkpoints/../escape'}, {**common,'url':'https://user:secret@example.com/weights'},
            {**common,'filename':'../escape'}, {**common,'url':'javascript:alert(1)'}]


def test_source_hints_identity_paging_and_no_implicit_acquisition():
    calls = []
    def fetch(name, **_):
        calls.append(name)
        return json.dumps({'models':declarations()}).encode()
    catalog = ComfyModelCatalog(fetch=fetch)
    assert not calls
    page = catalog.search('Example',category='checkpoints',limit=2)
    assert page['total_matches'] == 3 and page['skipped_entries'] == 4 and page['has_more']
    assert not any(page['effects'].values()) and calls == ['model-list.json']
    assert page['entries'][0]['review_source'] is None and 'importer' in page['entries'][0]['unsupported_reason']
    assert page['entries'][1]['review_source']['kind'] == 'direct_url'
    second = catalog.search('Example',category='checkpoints',limit=2,offset=2)
    model = second['entries'][0]
    assert model['save_path'] == 'checkpoints/SDXL'
    assert model['review_source'] == {'kind':'huggingface','repository_id':'example/weights','filename':'weights.safetensors','revision':'v2'}
    model['review_source']['filename'] = 'tampered'
    assert catalog.search('Example',offset=2)['entries'][0]['review_source']['filename'] == 'weights.safetensors'
    assert not second['has_more'] and calls == ['model-list.json']
    assert not catalog.search('Example',category='vae')['entries']


def test_model_cache_failure_is_bounded_and_unsupported_records_are_explicit():
    now = [0]
    broken = [False]
    calls = []
    def fetch(name, **_):
        calls.append(name)
        if broken[0]:
            raise OSError('private details')
        return json.dumps({'models':declarations()+[
            {'name':'Old clip','filename':'clip.pt','save_path':'clip','url':'https://example.com/clip.pt'},
            {'name':'Unsupported category','filename':'x.pt','save_path':'custom','url':'https://example.com/x.pt'}]}).encode()
    catalog = ComfyModelCatalog(fetch=fetch,clock=lambda:now[0])
    assert catalog.search('Old clip')['entries'][0]['category'] == 'text_encoders'
    assert catalog.search('Unsupported')['entries'][0]['review_source'] is None
    broken[0] = True
    stale = catalog.search('Old clip',refresh=True)
    assert stale['stale'] and stale['warning'] == 'Model catalog could not be reached'
    count = len(calls)
    assert catalog.search('Old clip',refresh=True)['stale'] and len(calls) == count
    for options in ({'offset':-1},{'offset':True},{'limit':51},{'category':'../checkpoints'}):
        with pytest.raises(ComfyCatalogError):
            catalog.search('Example',**options)


def test_model_search_uses_existing_scope_and_cannot_smuggle_a_download(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_extensions import ComfyExtensionInventory
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.product_artifacts import ProductArtifactStore
    from .test_comfy_extensions import _directory
    directory, lifecycle = _directory(tmp_path,ComfyExtensionInventory(tmp_path/'state',tmp_path/'source'))
    directory.model_catalog = ComfyModelCatalog(fetch=lambda name,**_:json.dumps({'models':declarations()}).encode())
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),ProductArtifactStore(tmp_path/'artifacts'),PrivateWorkerComfyInstanceProvider(lifecycle))
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime,supervisors=directory))
    context = ApplicationServiceContext('search',ApplicationPrincipal.internal('tester',('comfy:manage',)))
    payload = {'action':'model_catalog_search','query':'Example','offset':0,'limit':2}
    result = registry.invoke('comfy.manage',context,payload)
    assert result.ok and len(result.result['entries']) == 2
    assert not registry.invoke('comfy.manage',context,{**payload,'download':True}).ok
    denied = ApplicationServiceContext('search',ApplicationPrincipal.internal('tester',()))
    assert not registry.invoke('comfy.manage',denied,payload).ok
