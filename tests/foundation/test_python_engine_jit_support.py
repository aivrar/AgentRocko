import hashlib
import io
import json
from pathlib import Path
import tarfile
import time

import pytest

from agent_rocko import python_engine_jit_support as jit
from agent_rocko.python_release_preparation import locked_wheel_closure,resolve_wheel_size,_direct_wheel_hosts


@pytest.mark.parametrize('component',sorted(jit.COMPONENTS))
def test_current_managed_engines_bind_the_qualified_support_and_compiler_pins(component):
    identity=jit.source_identity(component)
    assert identity['compiler_packages']=={'nvidia-cuda-nvcc':'13.0.88','nvidia-cuda-crt':'13.0.88',
        'nvidia-cuda-cccl':'13.0.85','nvidia-nvvm':'13.0.88'}
    assert 'inputs/cuda-jit-support.tar.gz' in identity
    assert identity['normalizer_sha256']==hashlib.sha256(Path(jit.__file__).read_bytes()).hexdigest()


@pytest.mark.parametrize('component',sorted(jit.COMPONENTS))
@pytest.mark.parametrize('hazard',[None,'escape','missing','special'])
def test_prepared_support_keeps_only_safe_compiler_files_and_the_fixed_launcher(tmp_path,monkeypatch,component,hazard):
    root=Path(__file__).resolve().parents[2]
    base=jit.support_lock(component)
    support=tmp_path/'compiler.tar.gz'
    with tarfile.open(support,'w:gz')as archive:
        for name,data in [('support/bin/ar-g++',b'compiler'),('old-package/old.py',b'not copied')]:
            if hazard=='missing' and name=='support/bin/ar-g++':continue
            info=tarfile.TarInfo(name);info.size=len(data);archive.addfile(info,io.BytesIO(data))
        link=tarfile.TarInfo('support/cuda/bin');link.type=tarfile.SYMTYPE
        link.linkname='/outside' if hazard=='escape' else '../../python/lib/python3.12/site-packages/nvidia/cu13/bin'
        archive.addfile(link)
        if hazard=='special':
            special=tarfile.TarInfo('support/fifo');special.type=tarfile.FIFOTYPE;archive.addfile(special)
    notice=tmp_path/'notice';notice.write_bytes(b'compiler attribution')
    def local(row):
        if row['relative_path']==base['isolated_runtime']['support_archive']:return support
        if row['relative_path'].startswith('bin/'):return root/row['source_uri'].removeprefix('ar-bundled://product/')
        return notice
    monkeypatch.setattr(jit,'local_input',local)
    (tmp_path/'inputs').mkdir()
    if hazard:
        with pytest.raises(ValueError,match='link escapes|missing its compiler|special file'):
            jit.prepare_support(component,tmp_path,cancelled=lambda:False,deadline=time.monotonic()+10)
        return
    result=jit.prepare_support(component,tmp_path,cancelled=lambda:False,deadline=time.monotonic()+10)
    with tarfile.open(result['support'])as archive:
        assert set(archive.getnames())=={'support/bin/ar-g++','support/cuda/bin'}
    for value in (b'CUDA_HOME',b'NVCC_CCBIN',b'NVCC_PREPEND_FLAGS="--threads=1"',b'CXX=',b'LD_LIBRARY_PATH'):
        assert value in result['launcher']
    assert ('-m sglang.launch_server' if component.endswith('sglang') else '-m vllm.entrypoints.cli.main').encode() in result['launcher']
    assert len(result['required'])==(5 if component.endswith('sglang') else 4)
    assert (jit.CUDA_TILE_URL in result['direct']) is component.endswith('sglang')
    if component.endswith('sglang'):
        assert 'cuda-tile @ '+jit.CUDA_TILE_URL+'\n' in result['requirements']
        assert '#sha256' not in result['requirements']


def cuda_lock(*,url=jit.CUDA_TILE_URL,digest=jit.CUDA_TILE_SHA256,size=jit.CUDA_TILE_BYTES):
    return (f"lock-version = '1.0'\n[[packages]]\nname='cuda-tile'\nversion='1.6.0rc5'\n"
        f"[packages.archive]\nurl='{url}'\nsize={size}\nhashes={{sha256='{digest}'}}\n").encode()


def test_sglang_only_accepts_the_one_hashed_nvidia_wheel_without_a_general_index():
    direct=frozenset({jit.CUDA_TILE_URL})
    result=locked_wheel_closure(cuda_lock(),architecture='x86_64',glibc_minor=39,
        required_packages={'cuda-tile':'1.6.0rc5'},direct_wheel_urls=direct)
    assert result['download_bytes']==353300 and result['wheels'][0]['sha256']==jit.CUDA_TILE_SHA256
    assert 'pypi.nvidia.com' in _direct_wheel_hosts(jit.CUDA_TILE_URL,direct)
    assert 'pypi.nvidia.com' not in _direct_wheel_hosts(jit.CUDA_TILE_URL,frozenset())
    assert resolve_wheel_size(jit.CUDA_TILE_URL,deadline=time.monotonic()+2,cancelled=lambda:False,direct_wheel_urls=direct)==353300


@pytest.mark.parametrize('change',['not-opted-in','hash','size','other-wheel'])
def test_nvidia_exception_does_not_allow_substitution(change):
    url=jit.CUDA_TILE_URL.replace('rc5','rc6')if change=='other-wheel'else jit.CUDA_TILE_URL
    payload=cuda_lock(url=url,digest='0'*64 if change=='hash'else jit.CUDA_TILE_SHA256,
        size=42 if change=='size'else jit.CUDA_TILE_BYTES)
    with pytest.raises(ValueError):
        locked_wheel_closure(payload,architecture='x86_64',glibc_minor=39,required_packages={'cuda-tile':'1.6.0rc5'},
            direct_wheel_urls=frozenset()if change=='not-opted-in'else frozenset({url}))
