import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko import tabby_release_preparation as module
from agent_rocko.python_release_preparation import locked_wheel_closure


def project():
    torch='https://download.pytorch.org/whl/cu130/torch-2.11.0%2Bcu130-cp312-cp312-manylinux_2_28_x86_64.whl'
    exl='https://github.com/turboderp-org/exllamav3/releases/download/v1.6.3/exllamav3-1.6.3%2Bcu132.torch2.11.0-cp312-cp312-linux_x86_64.whl'
    return {'project':{'dependencies':['fastapi>=0.115','numpy'], 'optional-dependencies':{'cu13':[
        'torch @ '+torch+" ; platform_system == 'Linux' and python_version == '3.12'",
        'exllamav3 @ '+exl+" ; platform_system == 'Linux' and python_version == '3.12'",
        "exllamav3 @ https://invalid.example/windows.whl ; platform_system == 'Windows'",
        "triton ; platform_system == 'Linux'",'flash-linear-attention>=0.5.0']}}}


def test_tabby_selects_the_source_declared_linux_pair_and_keeps_compiler_minor():
    text,required,urls=module.paired_requirements(project(),python_version='3.12.14')
    assert required['torch']=='2.11.0+cu130'
    assert required['exllamav3']=='1.6.3+cu132.torch2.11.0'
    assert required['nvidia-cuda-nvcc']=='13.0.88'
    assert len(urls)==2 and 'invalid.example' not in text


@pytest.mark.parametrize('change',['foreign','abi-mismatch','missing-pair'])
def test_changed_or_unmatched_direct_pairs_are_refused(change):
    value=project()
    lines=value['project']['optional-dependencies']['cu13']
    if change=='foreign':lines[1]=lines[1].replace('github.com','example.com')
    elif change=='abi-mismatch':lines[1]=lines[1].replace('torch2.11.0','torch2.10.0')
    else:lines.pop(1)
    with pytest.raises(ValueError):module.paired_requirements(value,python_version='3.12.14')


def test_only_an_explicit_source_paired_wheel_can_use_archive_metadata():
    _,required,urls=module.paired_requirements(project(),python_version='3.12.14')
    url=next(v for v in urls if 'exllamav3' in v)
    version=required['exllamav3']
    lock=(f'lock-version = "1.0"\n[[packages]]\nname="exllamav3"\nversion={json.dumps(version)}\n'
        f'[packages.archive]\nurl={json.dumps(url)}\nsize=123\n[packages.archive.hashes]\nsha256="'+ 'a'*64+'"\n').encode()
    kwargs=dict(architecture='x86_64',glibc_minor=39,required_packages={'exllamav3':version})
    with pytest.raises(ValueError):locked_wheel_closure(lock,**kwargs)
    result=locked_wheel_closure(lock,**kwargs,direct_wheel_urls=urls)
    assert result['wheels'][0]['url']==url and result['wheels'][0]['bytes']==123
    with pytest.raises(ValueError):locked_wheel_closure(lock,**kwargs,direct_wheel_urls=frozenset({'https://example.com/arbitrary.whl'}))


def test_compiler_asset_can_follow_a_moved_portable_directory_but_must_match(tmp_path,monkeypatch):
    portable=tmp_path/'Some drive'/'Rocko';control=portable/'guardian-state/application-source';control.mkdir(parents=True)
    asset=portable/'config/product/component-pack-assets/compiler.blob';asset.parent.mkdir(parents=True);asset.write_bytes(b'compiler')
    installed=tmp_path/'installed';installed.mkdir()
    monkeypatch.setattr(module,'resolve_product_source_root',lambda:installed)
    monkeypatch.setenv('AGENT_ROCKO_SOURCE_UPDATE_ROOT',str(control))
    row={'source_uri':'ar-bundled://product/config/product/component-pack-assets/compiler.blob','size_bytes':8,
        'sha256':hashlib.sha256(b'compiler').hexdigest()}
    assert module.local_input(row)==asset
    asset.write_bytes(b'tampered')
    with pytest.raises(RuntimeError):module.local_input(row)
