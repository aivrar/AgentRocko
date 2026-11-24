"""Real filesystem publication, no second download, and service permission boundaries."""
import errno
import hashlib
import json
from pathlib import Path
import threading

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_model_bindings import ComfyModelBindings, ComfyModelBindingError
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory, ComfySupervisorError
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.model_hub import ModelHubDownloadManager, ModelHubConflict, ModelHubUnavailable
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_comfy_private_supervisor import _authorities, _supervisor


@pytest.fixture
def assets(tmp_path):
    hub = ModelHubDownloadManager(tmp_path/'hub')
    content = b'fixture weights' * 1024
    source = {'kind':'huggingface_file','repository_id':'Test/VAE','revision':'a'*40,
              'filename':'weights/model.safetensors','sha256':hashlib.sha256(content).hexdigest()}
    path = hub._destination(source['repository_id'], source['revision'], source['filename'])
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    receipt = {**{k:source[k] for k in ('repository_id','revision','filename','sha256')},
               'binding':source,'size_bytes':len(content)}
    path.with_name(path.name+'.agent-rocko-model.json').write_text(json.dumps(receipt))
    return ComfyModelBindings(tmp_path/'comfy',hub), source, path


def test_review_bind_repeat_restore_and_remove_keep_one_copy(assets):
    store, source, original = assets
    planned = store.bind('vae',source)
    assert planned['status']=='planned' and not planned['verified']
    assert not store.root.exists()
    bound = store.bind('vae',source,dry_run=False)
    entry = bound['binding']; target=store.models/'vae'/entry['name']
    assert target.samefile(original) and bound['verified']
    assert store.bind('vae',source,dry_run=False)==bound
    restored = ComfyModelBindings(store.root,store.hub)
    inventory = restored.inventory()
    assert inventory['bindings']==[{**entry,'present':True}]
    assert inventory['available']==[{'source':source,'size_bytes':original.stat().st_size}]
    assert restored.remove(entry['binding_id'])['removed']
    assert not target.exists() and original.exists()
    assert not restored.remove(entry['binding_id'])['removed']


def test_direct_hub_download_binds_from_inventory_without_a_second_copy(tmp_path):
    artifacts = ProductArtifactStore(tmp_path/'artifacts')
    hub = ModelHubDownloadManager(tmp_path/'hub', artifact_store=artifacts)
    content = b'direct fixture weights' * 1024
    downloaded = hub.model_root/'direct'/'fixture'/'transfer.bin'
    downloaded.parent.mkdir(parents=True)
    downloaded.write_bytes(content)
    entry = {'destination': downloaded, 'status': 'running', 'maximum_bytes': len(content),
             'kind': 'safetensors', 'filename': 'direct.safetensors', 'source_kind': 'direct_url',
             'source_origin': 'https://example.com', 'repository_id': None, 'revision': None,
             'bytes_downloaded': len(content), 'sha256': hashlib.sha256(content).hexdigest()}
    entry['binding'] = hub._import_direct(entry, entry)
    hub._write_file_receipt(entry)
    downloaded.unlink()  # Completed transfer staging is not the durable model.
    store = ComfyModelBindings(tmp_path/'comfy', hub)
    inventory = store.inventory()
    source = inventory['available'][0]['source']
    assert source == {**entry['binding'], 'filename': entry['filename'], 'sha256': entry['sha256']}
    assert store.bind('vae', source)['status'] == 'planned'
    bound = store.bind('vae', source, dry_run=False)
    original = hub.resolve_downloaded_file(source)
    target = store.models/'vae'/bound['binding']['name']
    assert target.samefile(original) and target.read_bytes() == content
    assert store.inventory()['bindings'][0]['source'] == source
    assert store.remove(bound['binding']['binding_id'])['removed']
    assert original.is_file() and not target.exists()
    with pytest.raises(ValueError, match='exact downloaded'):
        store.bind('vae', {**source, 'sha256': '0'*64}, dry_run=False)
    def cancel():
        raise InterruptedError('cancelled')
    with pytest.raises(InterruptedError):
        store.bind('vae', source, dry_run=False, check_active=cancel)
    original.write_bytes(b'x'*len(content))
    with pytest.raises(ModelHubConflict, match='artifact verification'):
        store.bind('vae', source, dry_run=False)
    assert not target.exists()


@pytest.mark.parametrize('damage',['hash','receipt','symlink','category','traversal'])
def test_invalid_downloads_never_publish(assets,damage):
    store,source,original=assets
    category='vae'
    if damage=='hash': original.write_bytes(b'x'*original.stat().st_size)
    elif damage=='receipt': original.with_name(original.name+'.agent-rocko-model.json').write_text('{}')
    elif damage=='symlink':
        real=original.with_suffix('.real'); original.rename(real)
        try: original.symlink_to(real)
        except OSError: pytest.skip('Symlinks unavailable to this test user')
    elif damage=='category': category='../../custom_nodes'
    else: source={**source,'filename':'../../outside.safetensors'}
    with pytest.raises((ComfyModelBindingError,ModelHubConflict,ModelHubUnavailable,ValueError)):
        store.bind(category,source,dry_run=False)
    assert not store.root.exists()


def test_cancellation_during_hash_never_publishes(assets):
    store,source,_=assets
    calls=0
    def check():
        nonlocal calls
        calls+=1
        if calls==2: raise InterruptedError('Cancelled')
    with pytest.raises(InterruptedError): store.bind('vae',source,dry_run=False,check_active=check)
    assert not store.root.exists()


def test_conflicts_and_link_errors_do_not_copy_or_replace(assets,monkeypatch):
    store,source,_=assets
    import agent_rocko.comfy_model_bindings as module
    def unavailable(*args,**kwargs): raise OSError(errno.EPERM,'link permission refused')
    monkeypatch.setattr(module.os,'link',unavailable)
    with pytest.raises(ComfyModelBindingError,match='model link'): store.bind('vae',source,dry_run=False)
    assert not list(store.models.rglob('*.safetensors'))
    plan=store.bind('vae',source)
    target=store.models/'vae'/plan['binding']['name']; target.write_bytes(b'Unrelated')
    with pytest.raises(ComfyModelBindingError,match='different content'): store.bind('vae',source,dry_run=False)
    assert target.read_bytes()==b'Unrelated'


def test_link_publication_can_recover_a_lost_receipt_write(assets,monkeypatch):
    store,source,original=assets
    import agent_rocko.comfy_model_bindings as module
    real_replace=module.os.replace
    with monkeypatch.context() as patch:
        patch.setattr(module.os,'replace',lambda *a: (_ for _ in ()).throw(OSError('receipt unavailable')))
        with pytest.raises(OSError,match='receipt unavailable'): store.bind('vae',source,dry_run=False)
    bound=store.bind('vae',source,dry_run=False)
    assert (store.models/'vae'/bound['binding']['name']).samefile(original)
    assert len(store.inventory()['bindings'])==1


def test_binding_services_enforce_scopes_review_and_stopped_removal(assets,tmp_path):
    store,source,_=assets
    containment,lifecycle=_authorities(tmp_path)
    supervisors=ComfySupervisorDirectory(source_root=tmp_path/'core',state_root=store.root,
        cache_root=tmp_path/'cache',log_root=tmp_path/'logs',containment=containment,lifecycle=lifecycle,require_linux=False)
    runtime=ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path/'ops.sqlite3'),ProductArtifactStore(tmp_path/'artifacts'),PrivateWorkerComfyInstanceProvider(lifecycle))
    registry=build_application_service_registry(build_comfy_application_service_bindings(runtime,supervisors=supervisors,model_bindings=store))
    def invoke(payload,scopes=('comfy:manage',)):
        context=ApplicationServiceContext('binding-request',ApplicationPrincipal.internal('tester',scopes))
        return registry.invoke('comfy.manage',context,payload)
    payload={'action':'model_bind','category':'vae','source':source}
    assert not invoke(payload,()).ok and not store.root.exists()
    assert invoke(payload).result['status']=='planned' and not store.root.exists()
    bound=invoke({**payload,'dry_run':False}); assert bound.ok
    assert invoke({'action':'model_assets'}).result['bindings'][0]['present']
    remove={'action':'model_unbind','binding_id':bound.result['binding']['binding_id']}
    supervisors._starting=1
    denied=invoke(remove); assert not denied.ok
    supervisors._starting=0
    assert invoke(remove).result['removed']


def test_pending_start_remains_counted_until_every_start_caller_exits(tmp_path,monkeypatch):
    supervisor,containment,lifecycle=_supervisor(tmp_path)
    directory=ComfySupervisorDirectory(source_root=supervisor.source_root,state_root=tmp_path/'directory',
        cache_root=tmp_path/'cache',log_root=tmp_path/'logs',containment=containment,lifecycle=lifecycle,require_linux=False)
    entered=threading.Barrier(3); release=threading.Event()
    def start(): entered.wait(timeout=5); release.wait(timeout=5); return 'ready'
    monkeypatch.setattr(directory,'_new_supervisor',lambda _:supervisor)
    monkeypatch.setattr(directory,'_save_configuration',lambda _:None)
    monkeypatch.setattr(supervisor,'start',start)
    threads=[threading.Thread(target=directory.start,args=(supervisor.configuration,)) for _ in range(2)]
    for thread in threads: thread.start()
    try:
        entered.wait(timeout=5)
        assert directory._starting==2
        with pytest.raises(ComfySupervisorError,match='Stop Comfy'):
            directory.remove_model_binding(None,'unused',check_active=lambda:None)
    finally:
        release.set()
        for thread in threads: thread.join(timeout=5)
    assert directory._starting==0
