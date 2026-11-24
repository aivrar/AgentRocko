import hashlib
import json

import pytest

from agent_rocko import model_hub
from agent_rocko.model_hub import ModelHubDownloadManager
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings
from tests.foundation.test_model_hub import _context
from agent_rocko.product_artifacts import ProductArtifactStore


def store_file(manager, repository, filename):
    revision='a'*40
    path=manager.model_root/('models--'+repository.replace('/','--'))/'snapshots'/revision/filename
    path.parent.mkdir(parents=True,exist_ok=True)
    data=b'x'
    path.write_bytes(data)
    binding={'kind':'huggingface_file','repository_id':repository,'revision':revision,
        'filename':filename,'sha256':hashlib.sha256(data).hexdigest()}
    manager._write_file_receipt(dict(binding,destination=path,bytes_downloaded=len(data),binding=binding))
    return binding


def test_cursor_reaches_past_512_files_and_legacy_shape_is_unchanged(tmp_path):
    manager=ModelHubDownloadManager(tmp_path/'hub')
    try:
        for index in range(520):
            store_file(manager,'Qwen/example',f'part-{index:04}.gguf')
        legacy=manager.inventory(limit=512)
        assert set(legacy) == {'schema_version','models','returned','has_more','single_copy_shared_cache'}
        assert legacy['returned'] == 512 and legacy['has_more']
        first=manager.inventory(limit=512,cursor=None)
        assert {k:v for k,v in first.items() if k not in {'next_cursor','incomplete'}} == legacy
        last=manager.inventory(limit=512,cursor=first['next_cursor'])
        assert last['returned'] == 8 and not last['has_more'] and last['next_cursor'] is None
        names=[row['filename'] for row in first['models']+last['models']]
        assert len(set(names)) == 520 and names[-1] == 'part-0519.gguf'
        assert not first['incomplete'] and not last['incomplete']
    finally:
        manager.shutdown()


def test_repository_filter_reads_only_its_receipts_and_service_accepts_cursor(tmp_path,monkeypatch):
    manager=ModelHubDownloadManager(tmp_path/'hub')
    try:
        store_file(manager,'A/other','large.gguf')
        wanted=store_file(manager,'Qwen/example','model.gguf')
        store_file(manager,'Qwen/example','mmproj.gguf')
        reader=model_hub.read_bounded_json
        inspected=[]
        def tracked(path,**kwargs):
            inspected.append(str(path))
            assert 'models--A--other' not in str(path)
            return reader(path,**kwargs)
        monkeypatch.setattr(model_hub,'read_bounded_json',tracked)
        services=build_application_service_registry(build_model_hub_application_service_bindings(manager))
        result=services.invoke('models.hub.read',_context(),
            {'action':'inventory','limit':1,'repository_id':'Qwen/example','cursor':None})
        assert result.ok, result.as_dict()
        assert result.result['has_more'] and len(inspected) == 2
        page=manager.inventory(limit=1,repository_id='Qwen/example',cursor=result.result['next_cursor'])
        assert not page['has_more'] and page['models'][0]['binding'] == wanted
        with pytest.raises(ValueError,match='filter'):
            manager.inventory(repository_id='A/other',cursor=result.result['next_cursor'])
    finally:
        manager.shutdown()


@pytest.mark.parametrize('cursor',[{},[],True,{'repository_id':None,'after':['x','a','../bad']}])
def test_invalid_cursor_fails_before_disk_scan(tmp_path,cursor,monkeypatch):
    manager=ModelHubDownloadManager(tmp_path/'hub')
    def forbidden(*args,**kwargs):
        raise AssertionError('invalid cursor reached receipt I/O')
    monkeypatch.setattr(model_hub,'read_bounded_json',forbidden)
    try:
        with pytest.raises(ValueError):
            manager.inventory(cursor=cursor)
    finally:
        manager.shutdown()


@pytest.mark.parametrize('same_bytes',[False,True])
def test_same_name_direct_downloads_are_not_skipped_at_page_boundary(tmp_path,same_bytes):
    store=ProductArtifactStore(tmp_path/'artifacts')
    manager=ModelHubDownloadManager(tmp_path/'hub',artifact_store=store)
    try:
        for index in range(2):
            data=b'GGUF-a' if same_bytes or index == 0 else b'GGUF-b'
            manifest=store.put_bytes(data,media_type='application/octet-stream',producer='fixture')
            receipt=manager.model_root/'direct'/(str(index)*64)/'transfer.bin.agent-rocko-model.json'
            receipt.parent.mkdir(parents=True)
            receipt.write_text(json.dumps({'repository_id':None,'revision':None,'filename':'model.gguf',
                'size_bytes':len(data),'sha256':manifest.sha256,
                'binding':{'kind':'product_artifact','artifact_id':manifest.artifact_id},
                'single_copy_shared_cache':True,'source_kind':'direct_url',
                'source_origin':'https://models.example','kind':'gguf'}),encoding='utf-8')
        first=manager.inventory(limit=1,cursor=None)
        assert first['returned'] == 1 and first['has_more']
        second=manager.inventory(limit=1,cursor=first['next_cursor'])
        assert second['returned'] == 1 and not second['has_more']
    finally:
        manager.shutdown()


def test_paged_default_is_small_and_legacy_default_is_preserved(tmp_path):
    manager=ModelHubDownloadManager(tmp_path/'hub')
    try:
        for index in range(24):
            store_file(manager,'Qwen/example',f'part-{index:03}.gguf')
        assert manager.inventory()['returned'] == 24
        page=manager.inventory(cursor=None)
        assert page['returned'] == 16 and page['has_more']
    finally:
        manager.shutdown()
