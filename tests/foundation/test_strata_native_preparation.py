from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from agent_rocko import strata_native_preparation as native


def test_native_descriptor_binds_source_patch_toolchain_and_hardware(monkeypatch):
    monkeypatch.setattr(native, 'identity', lambda:'a'*64)
    value=native.descriptor('86;89')
    assert native.validate(value)==value
    assert value['revision']==native.REVISION
    assert value['patch_sha256']==hashlib.sha256(native.PATCH).hexdigest()
    for field in ('revision','source_url','patch_sha256','preimage_sha256','toolchain_sha256','builder_sha256','cmake_source_sha256'):
        changed=deepcopy(value);changed[field]='wrong'
        with pytest.raises(ValueError):native.validate(changed)
    for bad in ('native','86;86','89;86','8.6','86;../../x',None):
        with pytest.raises(ValueError):native.descriptor(bad)
    assert native.descriptor('89')!=value


def test_refined_patch_keeps_partially_visible_finite_v2_limits():
    assert b'!std::filesystem::exists(path / "memory.max") &&' in native.PATCH
    assert b'!std::filesystem::exists(path / "memory.current")) continue;' in native.PATCH
    assert hashlib.sha256(native.PATCH).hexdigest()=='c02c0a92b4e6e37fc7e15c70b2888884800909fc4f140d384856c00b6672d70d'
    assert b'while (controllers >> controller) if (controller == "memory")' in native.PATCH


def fixture(tmp_path,monkeypatch,*,pin='f'*40):
    monkeypatch.setattr(native,'identity',lambda:'a'*64)
    monkeypatch.setattr(native,'detected_architectures',lambda:'86')
    work=tmp_path/'work';work.mkdir()
    engine=work/'engine';engine.mkdir()
    files={'strata':b'old-main','libstrata_kq.so':b'old-kq','strata-vision':b'old-vision','BUILD.json':b'{"publisher":true}'}
    for name,data in files.items():(engine/name).write_bytes(data)
    (engine/'engine-component.json').write_text(json.dumps({'build_id':'publisher','files':[
        {'path':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()} for name,data in files.items()]}))
    gguf=work/'gguf';(gguf/'ggml').mkdir(parents=True)
    (gguf/'ggml/CMakeLists.txt').write_text('project(ggml)')
    (gguf/'LICENSE').write_text('MIT ggml')
    text='GIT_TAG '+pin
    monkeypatch.setattr(native,'CMAKE_SHA256',hashlib.sha256(text.encode()).hexdigest())
    def unpack(archive,tree,**kw):
        tree.mkdir();(tree/'CMakeLists.txt').write_text(text)
        (tree/'LICENSE').write_text('MIT Strata')
    monkeypatch.setattr(native,'unpack_release_source',unpack)
    monkeypatch.setattr(native,'patch_source',lambda *a,**kw:{'verified':True})
    monkeypatch.setattr(native,'memory_probe_source',lambda *a:'int main() {}')
    tools={'cmake':'cmake','cxx':'cxx','cuda':'nvcc','toolkit':'toolkit','environment':{},
        'cuda_options':[],'support_sha256':'b'*64,'cmake_sha256':'c'*64,'cuda_inputs':[],
        'download_bytes':30,'notices':b'tools'}
    monkeypatch.setattr(native,'prepare',lambda *a,**kw:tools)
    calls=[]
    class Runner:
        def run(self,request,argv,**kwargs):
            calls.append((argv,kwargs))
            if '--build' in argv:
                build=work/'native-build';build.mkdir()
                (build/'strata').write_bytes(b'new-main');(build/'libstrata_kq.so').write_bytes(b'new-kq')
            log=work/('log-'+str(len(calls)))
            if argv[0]==str(work/'native-memory-probe'):
                group='0::/agent-rocko/launch-test/workloads\n'.encode().hex()
                text='AR_STRATA_MEMORY_PROBE 1 3221225472 4294967296\nAR_STRATA_CGROUP_HEX '+group+'\nAR_STRATA_UNIFIED_CONTROLLERS_HEX \n'
            else:text=' (RUNPATH) Library runpath: [$ORIGIN/lib:$ORIGIN]\n (NEEDED) Shared library: [libc.so.6]\n' if argv[0]=='/usr/bin/readelf' else 'libc.so.6 => /lib/libc.so.6 (GLIBC_2.34)'
            log.write_text(text)
            return SimpleNamespace(status='completed',returncode=0,log_path=str(log),as_dict=lambda:{'status':'completed'})
    def download(url,path,**kwargs):path.write_bytes(b'archive')
    def run():return native.rebuild(native.descriptor('86'),work,engine=engine,gguf_root=gguf,
        gguf_revision='f'*40,downloader=download,cancelled=lambda:False,deadline=time.monotonic()+60,
        progress=lambda **kw:None,runner=Runner(),request_factory=lambda *a:a,cancellation=None,max_build_jobs=2)
    return run,work,engine,calls


def test_native_rebuild_uses_contained_targeted_offline_build_and_records_derivation(tmp_path,monkeypatch):
    run,work,engine,calls=fixture(tmp_path,monkeypatch)
    result=run()
    options=next(argv for argv,_ in calls if '-S' in argv)
    assert '-DSTRATA_GGML_DIR='+str(work/'gguf') in options
    assert '-DFETCHCONTENT_FULLY_DISCONNECTED=ON' in options
    assert '-DCMAKE_CUDA_ARCHITECTURES=86' in options
    assert '-DSTRATA_PORTABLE=ON' in options
    assert next(argv for argv,_ in calls if '--build' in argv)[-5:]==['--target','strata','strata_kq','--parallel','2']
    assert next(kw for argv,kw in calls if argv[0]=='/usr/bin/readelf')['environment_overrides']['LD_LIBRARY_PATH']==str(engine)
    assert result['proof']['memory_probe']['available_bytes']==3221225472
    assert '/workloads' in result['proof']['memory_probe']['cgroup']
    assert engine.joinpath('strata').read_bytes()==b'new-main'
    assert engine.joinpath('strata-vision').read_bytes()==b'old-vision'
    assert result['proof']['outputs']['strata']['publisher_sha256']==hashlib.sha256(b'old-main').hexdigest()
    assert json.loads((engine/'publisher-engine-component.json').read_text())['build_id']=='publisher'
    assert json.loads((engine/'BUILD.json').read_text())['publisher'] is True
    assert json.loads((engine/'BUILD.json').read_text())['archs']==[86]
    manifest=json.loads((engine/'engine-component.json').read_text())
    for row in manifest['files']:
        path=engine/row['path']
        assert path.stat().st_size==row['bytes']
        assert hashlib.sha256(path.read_bytes()).hexdigest()==row['sha256']


def test_mismatched_ggml_pin_refuses_before_tools_or_compilation(tmp_path,monkeypatch):
    run,work,engine,calls=fixture(tmp_path,monkeypatch,pin='e'*40)
    with pytest.raises(ValueError,match='ggml revision'):run()
    assert not calls
    assert engine.joinpath('strata').read_bytes()==b'old-main'


def test_changed_hardware_refuses_before_download_or_build(tmp_path,monkeypatch):
    run,work,engine,calls=fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(native,'detected_architectures',lambda:'89')
    with pytest.raises(ValueError,match='GPUs changed'):run()
    assert not (work/'native-source.tar.gz').exists()
    assert not calls


def test_patch_preimage_refuses_unrecognized_source_before_patch_command(tmp_path):
    (tmp_path/'src/core').mkdir(parents=True)
    (tmp_path/'src/core/expert_source.cpp').write_text('unknown source')
    with pytest.raises(ValueError,match='exact reviewed native source'):
        native.patch_source(tmp_path,deadline=time.monotonic()+10,cancelled=lambda:False)
    assert not (tmp_path.parent/'ar-strata-hybrid-cgroup.patch').exists()


@pytest.mark.parametrize('dynamic,loader',[
    (' (RUNPATH) [$ORIGIN/lib:$ORIGIN]\n (NEEDED) [libc.so.6]', 'libc.so.6: version GLIBC_2.40 not found'),
    (' (RUNPATH) [/staging/native-tools]\n (NEEDED) [libc.so.6]', 'libc found'),
    (' (RUNPATH) [$ORIGIN/lib:$ORIGIN]\n (NEEDED) [libunknown.so]', 'library found'),
    (' (RUNPATH) [$ORIGIN/lib:$ORIGIN]\n (NEEDED) [libc.so.6]', ''),
])
def test_linkage_rejects_staging_paths_missing_versions_and_undeclared_libraries(dynamic,loader):
    with pytest.raises(ValueError):native.validate_linkage(dynamic,loader,{'libcublas.so.13'})


@pytest.mark.parametrize('ok,group,available',[(0,'0::/agent-rocko/launch-test/workloads\n',1),
    (1,'0::/\n',100),(1,'0::/other/child\n',100),(1,'0::/agent-rocko/launch-test/workloads\n',0)])
def test_memory_probe_refuses_failed_or_different_namespace_proofs(ok,group,available):
    text=f'AR_STRATA_MEMORY_PROBE {ok} {available} 4294967296\nAR_STRATA_CGROUP_HEX {group.encode().hex()}\nAR_STRATA_UNIFIED_CONTROLLERS_HEX \n'
    with pytest.raises(ValueError,match='preflight failed'):native.memory_probe_result(text)
