from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import beellama_release_assets as bee
from agent_rocko.native_release_preparation import NativeReleasePreparer
from agent_rocko.upstream_component_releases import _digest
from .test_native_release_preparation import archive_at


def source():
    value={'schema_version':1,'component_id':'inference.beellama','channel':'stable','version':'0.4.8',
        'revision':'a'*40,'upstream_ref':'v0.4.8','source_url':'https://github.com/Anbeeld/beellama.cpp/archive/'+'a'*40+'.tar.gz',
        'checked_at_ns':1,'metadata_sha256':'b'*64}
    value['resolution_sha256']=_digest(value)
    return value


def metadata(size=1292756313, digest='c'*64):
    url=bee.asset_url(source())
    return {'tag_name':'v0.4.8','draft':False,'prerelease':False,'assets':[{
        'name':url.rsplit('/',1)[1],'size':size,'digest':'sha256:'+digest,'browser_download_url':url}]}


def review(body=None):
    return bee.review_asset(source(),architecture='x86_64',fetcher=SimpleNamespace(fetch=lambda *a,**k:json.dumps(metadata()if body is None else body).encode()))


def test_exact_large_published_package_needs_no_compile_or_runtime_companion():
    value=review()
    assert value['recipe']==bee.RECIPE and value['may_compile'] is False
    assert value['asset']['bytes']==1292756313 and value['download_bytes_upper_bound']==1536*1024**2
    assert 'runtime_asset' not in value and 'runtime_support_sha256' not in value
    assert bee.validate_review(value)==value


def test_known_incomplete_published_asset_selects_the_managed_source_recipe():
    body=metadata(digest=next(iter(bee.UNSUPPORTED_ASSET_SHA256)))
    assert review(body)is None
    service=NativeReleasePreparer(runner=None,request_factory=None,
        metadata_fetcher=SimpleNamespace(fetch=lambda *a,**k:json.dumps(body).encode()))
    prepared=service.review(source(),architecture='x86_64')
    assert prepared['recipe']=='llama-cmake'and prepared['may_compile'] is True and prepared['asset']is None
    assert prepared['release']['version']=='0.4.8'


@pytest.mark.parametrize('bad',['repo','cuda13','cuda128','windows','version','digest','oversize','architecture','companion','compile'])
def test_review_refuses_unrelated_assets_or_changed_recipe(bad):
    value=deepcopy(review());asset=value['asset']
    if bad=='repo':value['release']['source_url']=value['release']['source_url'].replace('Anbeeld','vlisivka')
    elif bad=='cuda13':asset['url']=asset['url'].replace('cuda-12.4','cuda-13.3')
    elif bad=='cuda128':asset['url']=asset['url'].replace('cuda-12.4','cuda-12.8')
    elif bad=='windows':asset['url']=asset['url'].replace('ubuntu','win')
    elif bad=='version':asset['release_ref']='v0.4.7'
    elif bad=='digest':asset['sha256']='not a SHA'
    elif bad=='oversize':asset['bytes']=bee.MAX_DOWNLOAD+1
    elif bad=='architecture':value['architecture']='aarch64'
    elif bad=='companion':value['runtime_asset']={}
    else:value['may_compile']=True
    with pytest.raises(ValueError):bee.validate_review(value)


@pytest.mark.parametrize('bad',['prerelease','draft','digest','ambiguous','size'])
def test_publisher_metadata_must_be_exact(bad):
    body=metadata()
    if bad in {'prerelease','draft'}:body[bad]=True
    elif bad=='digest':body['assets'][0]['digest']=None
    elif bad=='ambiguous':body['assets']*=2
    else:body['assets'][0]['size']=bee.MAX_DOWNLOAD+1
    with pytest.raises(ValueError):review(body)


def test_unmatched_package_falls_back_without_selecting_a_newer_cuda_family():
    body=metadata();body['assets'][0]['name']=body['assets'][0]['name'].replace('12.4','13.3')
    assert review(body) is None
    assert bee.review_asset(source(),architecture='aarch64',fetcher=None) is None


@pytest.mark.parametrize('text,windows,valid',[(b'596.36\n',True,True),(b'551.61\n',True,True),(b'551.60\n',True,False),
    (b'550.54.14\n',False,True),(b'550.54.13\n',False,False),(b'N/A\n',False,False),(b'',True,False)])
def test_driver_qualification_baseline_matches_host_platform(text,windows,valid):
    if valid:bee.validate_driver(text,windows_host=windows)
    else:
        with pytest.raises(ValueError):bee.validate_driver(text,windows_host=windows)


@pytest.mark.parametrize('failure',[None,'missing','external','absolute','oversized'])
def test_dependency_proof_cannot_rely_on_image_cuda_libraries(tmp_path,failure):
    library=tmp_path/'libnccl.so.2';library.write_bytes(b'fixture')
    output=f'libnccl.so.2 => {library} (0x123)\nlibc.so.6 => /lib/libc.so.6 (0x456)\n'.encode()
    if failure=='missing':output=b'libnccl.so.2 => not found\n'
    elif failure=='external':output=b'libnccl.so.2 => /image/libnccl.so.2 (0x123)\n'
    elif failure=='absolute':output=b'/image/libnccl.so.2 (0x123)\nlibc.so.6 => /lib/libc.so.6 (0x456)\n'
    elif failure=='oversized':output=b'x'*(60*1024)
    if failure:
        with pytest.raises(ValueError):bee.validate_dependency_output(output,selected_paths=[library])
    else:bee.validate_dependency_output(output,selected_paths=[library])


@pytest.mark.parametrize('missing_nccl',[False,True])
def test_official_archive_carries_notices_and_its_own_cuda_closure(tmp_path,monkeypatch,missing_nccl):
    from agent_rocko import native_release_preparation as native
    archive=tmp_path/'upstream.tar.gz'
    libraries=['libllama.so','libggml-cuda.so','libcudart.so.12','libcublas.so.12','libcublasLt.so.12']+([]if missing_nccl else['libnccl.so.2'])
    entries=[('release/llama-server',b'fixture ELF','file')]+[('release/'+name,b'fixture '+name.encode(),'file')for name in libraries]
    entries += [('release/LICENSE.txt',b'upstream notice','file'),('release/NVIDIA-0-License.txt',b'cuda notice','file'),('release/NVIDIA-1-License.txt',b'nccl notice','file')]
    archive_at(archive,entries)
    body=metadata(archive.stat().st_size,hashlib.sha256(archive.read_bytes()).hexdigest());commands=[]
    def download(url,target,**kwargs):
        assert url==body['assets'][0]['browser_download_url'] and kwargs['maximum_bytes']==bee.MAX_DOWNLOAD
        assert kwargs['expected_sha256']==body['assets'][0]['digest'][7:]
        shutil.copyfile(archive,target)
        return {'sha256':kwargs['expected_sha256'],'bytes':target.stat().st_size}
    def run(phase,arguments,**kwargs):
        commands.append((phase,arguments,kwargs))
        assert phase not in {'build','configure'}
        if phase=='driver-probe':output=b'596.36\n'
        elif phase=='version-probe':output=b'version: 0.4.8 (build 0, commit unknown-dirty)\n'
        elif phase=='dependency-probe':
            dependency='/image/libnccl.so.2' if missing_nccl else str(tmp_path/'work/source/libnccl.so.2')
            output=f'libnccl.so.2 => {dependency} (0x123)\nlibc.so.6 => /lib/libc.so.6 (0x456)\n'.encode()
        else:output=b'--model --host --port --ctx-size --parallel\n'
        log=tmp_path/(str(len(commands))+'-'+phase+'.log');log.write_bytes(output)
        return SimpleNamespace(status='completed',returncode=0,log_path=str(log),log_sha256=hashlib.sha256(output).hexdigest(),as_dict=lambda:{'phase':phase})
    monkeypatch.setattr(native.shutil,'which',lambda name:'/usr/bin/'+name)
    preparer=NativeReleasePreparer(runner=SimpleNamespace(run=run),request_factory=lambda phase,_:phase,
        downloader=download,metadata_fetcher=SimpleNamespace(fetch=lambda *a,**k:json.dumps(body).encode()))
    value=preparer.review(source(),architecture='x86_64')
    if missing_nccl:
        with pytest.raises(ValueError,match='outside'):preparer.prepare(value,tmp_path/'work',architecture='x86_64',max_build_jobs=1,cancellation=threading.Event())
    else:
        result=preparer.prepare(value,tmp_path/'work',architecture='x86_64',max_build_jobs=1,cancellation=threading.Event())
        names={row['install_path']for row in result['lock']['payloads']}
        assert 'bin/libnccl.so.2' in names and 'bin/libcublasLt.so.12' in names
        assert {'notices/LICENSE.txt','notices/NVIDIA-0-License.txt','notices/NVIDIA-1-License.txt'} <= names
        assert any(phase=='dependency-probe'for phase,_,_ in commands)
        assert all('toolkit' not in str(arguments)for _,arguments,_ in commands)
