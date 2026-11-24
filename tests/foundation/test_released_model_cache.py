"""Owned model release retires clean pages only when warm retention lacks headroom."""
import os
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from .test_inference_model_fleet import _composition,_manager,_configuration


def save_route(manager,configuration,*,state='ready'):
    return manager._save_record({'schema_version':1,'instance_id':configuration.instance_id,
        'route_ref':configuration.route_ref,'state':state,'configuration':configuration.as_dict(),
        'configuration_sha256':configuration.semantic_sha256,'runtime_identity_sha256':'a'*64,
        'model_content_identity_sha256':'b'*64,'worker_generation':1 if state=='ready'else None,
        'principal_id':'test-operator','load_operation_id':'cache-load','release_operation_id':None,
        'failure_code':None,'created_at_ns':1,'updated_at_ns':2,'loaded_at_ns':2 if state=='ready'else None,'released_at_ns':None})


@pytest.mark.skipif(os.name!='posix',reason='POSIX clean-page advice')
@pytest.mark.parametrize('case',['retire','shared','healthy','error','no-supervisor'])
def test_release_cache_policy_keeps_data_and_never_blocks_release(tmp_path,monkeypatch,case):
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    configuration=_configuration(18500);save_route(manager,configuration)
    directory=composition[-1].huggingface_hub_root/'models--Test--FleetModel'/'snapshots'/configuration.model_binding.revision
    before={p:p.read_bytes()for p in directory.iterdir()if p.is_file()}
    model=SimpleNamespace(private_path=directory,binding=configuration.model_binding,
        content_identity_sha256='b'*64,projector=None,draft=None,companion=None)
    stopped=[];advised=[]
    if case!='no-supervisor':
        manager._supervisors[configuration.instance_id]=SimpleNamespace(model=model,stop=lambda:stopped.append(True))
    if case=='shared':
        save_route(manager,replace(configuration,instance_id='other-active-reader'),state='starting')
    def headroom(reserved):
        assert reserved==max(configuration.resource_request.ram_bytes,manager.resource_broker.budget.total.ram_bytes)
        return (999*1024**3,0)if case=='healthy'else None
    monkeypatch.setattr(manager.resource_broker,'pressure_guard',SimpleNamespace(verification_cache_headroom=headroom))
    def advice(fd,offset,length,hint):
        assert stopped, 'advice must follow the verified stop'
        assert offset==0 and length==os.fstat(fd).st_size and hint==os.POSIX_FADV_DONTNEED
        advised.append(length)
        if case=='error':raise OSError('synthetic advisory refusal')
    monkeypatch.setattr(os,'posix_fadvise',advice)
    def unexpected_resolution(*args):
        pytest.fail('release must not resolve or rehash model data for cache retirement')
    monkeypatch.setattr(manager.model_resolver,'resolve',unexpected_resolution)
    result=manager.release(configuration.instance_id,idempotency_key='cache-release',
        operation_id='cache-release-op',confirmed=True)
    assert result['route']['state']=='stopped' and result['route']['contained_process_count']==0
    assert not result['route']['published']
    assert {p:p.read_bytes()for p in before}==before
    assert len(advised)==(2 if case in{'retire','error'}else 0)


def test_cache_retirement_does_not_open_a_non_regular_file_as_data(tmp_path):
    from agent_rocko.verification_read_cache import retire_released_file_cache
    assert retire_released_file_cache(tmp_path)==0
    assert retire_released_file_cache(tmp_path/'missing')==0


def test_released_cache_walk_stops_at_its_work_budget(tmp_path,monkeypatch):
    import time
    import agent_rocko.inference_model_fleet as fleet
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    configuration=_configuration(18500)
    directory=composition[-1].huggingface_hub_root/'models--Test--FleetModel'/'snapshots'/configuration.model_binding.revision
    model=SimpleNamespace(private_path=directory,binding=configuration.model_binding,
        content_identity_sha256='b'*64,projector=None,draft=None,companion=None)
    clock=[0]
    def tick():
        clock[0]+=1;return clock[0]
    monkeypatch.setattr(fleet,'time',SimpleNamespace(monotonic=tick,time_ns=time.time_ns))
    result=manager._retire_released_model_cache(configuration,SimpleNamespace(model=model))
    assert result['cache_policy'].endswith(':bounded_work')
    assert result['cache_advised_files']<=1


@pytest.mark.skipif(os.name!='posix',reason='snapshot symlink policy')
def test_released_cache_skips_broken_links_and_directory_symlinks(tmp_path,monkeypatch):
    import agent_rocko.verification_read_cache as read_cache
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    configuration=_configuration(18500)
    directory=composition[-1].huggingface_hub_root/'models--Test--FleetModel'/'snapshots'/configuration.model_binding.revision
    (directory/'broken').symlink_to(directory/'absent')
    outside=tmp_path/'outside';outside.mkdir();(outside/'foreign').write_bytes(b'keep')
    (directory/'foreign-directory').symlink_to(outside,target_is_directory=True)
    model=SimpleNamespace(private_path=directory,binding=configuration.model_binding,
        content_identity_sha256='b'*64,projector=None,draft=None,companion=None)
    monkeypatch.setattr(manager.resource_broker,'pressure_guard',None)
    advised=[]
    monkeypatch.setattr(read_cache,'retire_released_file_cache',lambda path:advised.append(path)or path.stat().st_size)
    result=manager._retire_released_model_cache(configuration,SimpleNamespace(model=model))
    assert result['cache_errors']==1
    assert len(advised)==2 and all(path.is_relative_to(directory)for path in advised)
    assert (outside/'foreign').read_bytes()==b'keep'


@pytest.mark.skipif(os.name!='posix',reason='snapshot symlink policy')
@pytest.mark.parametrize('shared',[False,True])
def test_runtime_retirement_uses_only_large_owned_manifest_files(tmp_path,monkeypatch,shared):
    import agent_rocko.verification_read_cache as read_cache
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    configuration=_configuration(18500)
    target=tmp_path/'owned-runtime'/'components'/configuration.required_component_id
    root=target/'runtime';root.mkdir(parents=True)
    large=root/'large.so';large.touch();large.open('r+b').truncate(8*1024**2)
    small=root/'small.py';small.write_bytes(b'keep')
    external=tmp_path/'foreign.so';external.touch();external.open('r+b').truncate(8*1024**2)
    (root/'external.so').symlink_to(external)
    rows=[{'path':'large.so','bytes':large.stat().st_size},
          {'path':'small.py','bytes':4}, {'path':'external.so','bytes':external.stat().st_size},
          {'path':'../../foreign.so','bytes':external.stat().st_size}]
    (root/'runtime-manifest.json').write_text(json.dumps({'tree':{'files':rows}}))
    runtime=SimpleNamespace(component_id=configuration.required_component_id,
        runtime_identity_sha256='a'*64,working_directory=target.resolve(),
        native_component_root=tmp_path/'owned-runtime')
    model=SimpleNamespace(private_path=composition[-1].huggingface_hub_root/'models--Test--FleetModel'/'snapshots'/configuration.model_binding.revision,
        binding=configuration.model_binding,content_identity_sha256='b'*64,projector=None,draft=None,companion=None)
    if shared:save_route(manager,replace(configuration,instance_id='other-runtime-reader'),state='starting')
    monkeypatch.setattr(manager.resource_broker,'pressure_guard',None)
    advised=[]
    monkeypatch.setattr(read_cache,'retire_released_file_cache',lambda path:advised.append(path)or path.stat().st_size)
    result=manager._retire_released_model_cache(configuration,SimpleNamespace(model=model,runtime=runtime))
    if shared:
        assert result['cache_runtime_skipped_shared']==1 and large not in advised
    else:
        assert result['cache_runtime_advised_bytes']==8*1024**2
        assert result['cache_runtime_advised_files']==1 and result['cache_runtime_errors']==2
        assert large in advised
    assert external not in advised and small not in advised
    assert small.read_bytes()==b'keep' and large.stat().st_size==8*1024**2


def test_runtime_retirement_stops_before_reading_when_budget_is_spent(tmp_path,monkeypatch):
    from agent_rocko.verification_read_cache import retire_released_runtime_cache
    import agent_rocko.bounded_json as bounded
    target=tmp_path/'components'/'test-runtime';root=target/'runtime';root.mkdir(parents=True)
    (root/'runtime-manifest.json').write_text('{}')
    monkeypatch.setattr(bounded,'read_bounded_json',lambda *a,**k:pytest.fail('spent release budget must not read manifest'))
    runtime=SimpleNamespace(native_component_root=tmp_path,component_id='test-runtime',working_directory=target)
    assert retire_released_runtime_cache(runtime,deadline=time.monotonic()-1,advised=set())['cache_runtime_advised_bytes']==0
