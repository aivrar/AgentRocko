import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import threading
from types import SimpleNamespace

import pytest

from agent_rocko import native_pack_release_preparation as module
from agent_rocko.upstream_component_releases import _digest


def fixture(tmp_path):
    source = dict(schema_version=1, component_id='inference.magnitude', channel='stable', version='0.2.9',
        revision='a'*40, upstream_ref='@magnitudedev/cli@0.2.9', checked_at_ns=1, metadata_sha256='b'*64,
        source_url='https://github.com/magnitudedev/magnitude/archive/'+'a'*40+'.tar.gz')
    source['resolution_sha256'] = _digest(source)
    archive = tmp_path/'official.tar.gz'
    with tarfile.open(archive, 'w:gz') as output:
        for name, data in [('bin/magnitude-inference',b'fake-native'),('catalog/model-planner-inputs.bundle',b'planner'),
                ('runtime/NVRTC-LICENSE.txt',b'vendor license'),('runtime/libnvrtc.so.12',b'library')]:
            row=tarfile.TarInfo(name); row.size=len(data); output.addfile(row,io.BytesIO(data))
    url='https://github.com/magnitudedev/magnitude/releases/download/%40magnitudedev/cli%400.2.9/magnitude-icn-base-linux-x64-gnu.tar.gz'
    metadata = dict(tag_name=source['upstream_ref'],draft=False,prerelease=False,assets=[dict(
        name=Path(url).name,browser_download_url=url,size=archive.stat().st_size,digest='sha256:'+hashlib.sha256(archive.read_bytes()).hexdigest())])
    reviewed=module.review(source,architecture='x86_64',fetcher=SimpleNamespace(fetch=lambda *a,**k:json.dumps(metadata).encode()))
    return source,metadata,reviewed,archive


def test_native_asset_review_binds_publisher_and_adapter_without_install(tmp_path):
    from agent_rocko.optional_native_releases import OptionalNativeReleases
    from agent_rocko.python_release_preparation import validate_current_preparation_review,python_source_identity
    _,_,value,_=fixture(tmp_path)
    assert OptionalNativeReleases.supports('inference.magnitude')
    assert validate_current_preparation_review(value)==value
    old=python_source_identity(value)
    value['adapter_sha256']='c'*64
    assert python_source_identity(value)!=old
    with pytest.raises(ValueError): validate_current_preparation_review(value)


@pytest.mark.parametrize('change',['url','digest','duplicate'])
def test_no_foreign_asset_or_ambiguous_publisher_input(tmp_path,change):
    source,metadata,_,_=fixture(tmp_path)
    if change=='url':metadata['assets'][0]['browser_download_url']='https://example.com/engine.tar.gz'
    elif change=='digest':metadata['assets'][0]['digest']=None
    else:metadata['assets'].append(metadata['assets'][0].copy())
    with pytest.raises(ValueError):
        module.review(source,architecture='x86_64',fetcher=SimpleNamespace(fetch=lambda *a,**k:json.dumps(metadata).encode()))


def test_preparation_produces_native_pack_and_retains_exact_input(tmp_path):
    from agent_rocko.optional_release_scopes import OptionalReleaseScopes
    from agent_rocko.optional_components import load_optional_component_catalog
    source,_,value,archive=fixture(tmp_path)
    calls=[]
    def download(url,dest,**kwargs):
        if url==value['asset']['url']:
            assert kwargs['expected_sha256']==hashlib.sha256(archive.read_bytes()).hexdigest()
            shutil.copyfile(archive,dest)
        else:dest.write_bytes(b'Apache license')
    def run(phase,arguments,**kwargs):
        calls.append(arguments); log=tmp_path/(phase+'.log')
        log.write_text(json.dumps({'version':'0.1.0','api_version':1,'native_build':'0.1.0+src.fake',
            'target':'x86_64-unknown-linux-gnu','profile':'release','backends':['cpu','cuda']})
            if phase=='version-probe' else '--bind --instance-id --installation --model-store --cache-root --hf-cache')
        return SimpleNamespace(status='completed',returncode=0,log_path=str(log),as_dict=lambda:{'status':'completed'})
    prepared=module.NativePackReleasePreparer(runner=SimpleNamespace(run=run),downloader=download).prepare(
        value,tmp_path/'stage',architecture='x86_64',cancellation=threading.Event())
    lock=prepared['lock']
    assert lock['activation']=='native_inference_runtime'
    assert lock['isolated_runtime']['probe']['contains']=='0.1.0+src.fake'
    assert calls[0][-2:]==['version','--json']
    declaration=next(row for row in lock['files']if row['relative_path']=='inputs/installation.json')
    assert json.loads(Path(prepared['paths_by_sha256'][declaration['sha256']]).read_text())=={
        'schemaVersion':1,'nativeBuild':'0.1.0+src.fake'}
    meta=next(row for row in lock['files']if row['relative_path']=='inputs/ar-runtime-meta.json')
    assert json.loads(Path(prepared['paths_by_sha256'][meta['sha256']]).read_text())=={'apiVersion':1}
    assert {'file':'inputs/ar-runtime-meta.json','path':'ar-runtime-meta.json','mode':0o400} in lock['isolated_runtime']['copies']
    scopes=OptionalReleaseScopes(tmp_path/'state',tmp_path/'base',catalog=load_optional_component_catalog())
    scope=scopes.prepare(source,lock)
    scopes.retain_pack_artifacts(scope,prepared['paths_by_sha256'])
    assert scopes.selected(source['component_id']) is None
    assert scopes.read(scope)[0]['lock']==lock
    from agent_rocko.optional_native_releases import OptionalNativeReleases
    body=scopes.read(scope)[0]
    assert OptionalNativeReleases._matches_preparation(body,{'preparation':value})
    next(r for r in body['lock']['files'] if r['relative_path']=='inputs/runtime.tar.gz')['sha256']='f'*64
    assert not OptionalNativeReleases._matches_preparation(body,{'preparation':value})


def test_archive_special_members_refuse_before_any_outside_write(tmp_path):
    archive=tmp_path/'unsafe.tar.gz'
    with tarfile.open(archive,'w:gz') as out:
        row=tarfile.TarInfo('runtime/libnvrtc.so.12');row.type=tarfile.SYMTYPE;row.linkname='../escape';out.addfile(row)
    with pytest.raises(ValueError):
        module.inspect_archive(archive,tmp_path/'output',cancelled=lambda:False,deadline=__import__('time').monotonic()+30)
    assert not (tmp_path/'escape').exists()


def test_explicit_native_identity_can_name_a_build_without_a_source_suffix():
    identity={'version':'0.1.0','api_version':1,'native_build':'0.1.0',
        'target':'x86_64-unknown-linux-gnu','profile':'release','backends':['cuda']}
    assert module.binary_identity(json.dumps(identity).encode())=='0.1.0'


@pytest.mark.parametrize('change',['plain_version','wrong_build_version','missing_build','missing_api','wrong_api','wrong_target','debug','no_cuda'])
def test_native_identity_does_not_substitute_a_version_or_incompatible_build(change):
    identity={'version':'0.1.0','api_version':1,'native_build':'0.1.0+src.0a309829af532f407977c535',
        'target':'x86_64-unknown-linux-gnu','profile':'release','backends':['cpu','cuda','vulkan']}
    if change=='plain_version':data=b'0.1.0'
    else:
        if change=='wrong_build_version':identity['native_build']='0.2.0+src.example'
        elif change=='missing_build':identity.pop('native_build')
        elif change=='missing_api':identity.pop('api_version')
        elif change=='wrong_api':identity['api_version']=3
        elif change=='wrong_target':identity['target']='aarch64-unknown-linux-gnu'
        elif change=='debug':identity['profile']='debug'
        elif change=='no_cuda':identity['backends']=['cpu']
        data=json.dumps(identity).encode()
    with pytest.raises(ValueError):module.binary_identity(data)


def test_native_identity_accepts_api_version_2_capabilities_and_rejects_incomplete():
    v2 = {
        'version': '0.1.0',
        'api_version': 2,
        'native_build': '0.1.0+src.4b40bed04664498b3a25e4be',
        'capabilities': ['hardware', 'model_catalog', 'model_installed', 'model_assessment', 'model_downloads', 'model_residency', 'chat_streaming'],
        'target': 'x86_64-unknown-linux-gnu',
        'profile': 'release',
    }
    assert module.binary_identity(json.dumps(v2).encode()) == '0.1.0+src.4b40bed04664498b3a25e4be'
    missing_cap = dict(v2, capabilities=['hardware', 'chat_streaming'])
    with pytest.raises(ValueError):
        module.binary_identity(json.dumps(missing_cap).encode())


def test_preparation_v2_keeps_installation_manifest_clean_and_emits_sidecar(tmp_path):
    source, _, value, archive = fixture(tmp_path)

    def download(url, dest, **kwargs):
        if url == value['asset']['url']:
            shutil.copyfile(archive, dest)
        else:
            dest.write_bytes(b'Apache license')

    def run(phase, arguments, **kwargs):
        log = tmp_path / (phase + '.log')
        if phase == 'version-probe':
            log.write_text(json.dumps({
                'version': '0.1.0',
                'api_version': 2,
                'native_build': '0.1.0+src.v2build',
                'capabilities': ['hardware', 'model_installed', 'model_residency', 'chat_streaming'],
                'target': 'x86_64-unknown-linux-gnu',
                'profile': 'release',
            }))
        else:
            log.write_text('--bind --instance-id --installation --model-store --cache-root')
        return SimpleNamespace(status='completed', returncode=0, log_path=str(log), as_dict=lambda: {'status': 'completed'})

    prepared = module.NativePackReleasePreparer(runner=SimpleNamespace(run=run), downloader=download).prepare(
        value, tmp_path / 'stage-v2', architecture='x86_64', cancellation=threading.Event()
    )
    lock = prepared['lock']
    declaration = next(row for row in lock['files'] if row['relative_path'] == 'inputs/installation.json')
    install_doc = json.loads(Path(prepared['paths_by_sha256'][declaration['sha256']]).read_text())
    assert install_doc == {'schemaVersion': 1, 'nativeBuild': '0.1.0+src.v2build'}
    assert 'apiVersion' not in install_doc

    meta = next(row for row in lock['files'] if row['relative_path'] == 'inputs/ar-runtime-meta.json')
    meta_doc = json.loads(Path(prepared['paths_by_sha256'][meta['sha256']]).read_text())
    assert meta_doc == {'apiVersion': 2}
    assert lock['isolated_runtime']['copies'] == [
        {'file': 'inputs/installation.json', 'path': 'installation.json', 'mode': 0o400},
        {'file': 'inputs/ar-runtime-meta.json', 'path': 'ar-runtime-meta.json', 'mode': 0o400},
    ]


def test_project_maya_release_review_and_support():
    from agent_rocko.optional_native_releases import OptionalNativeReleases
    from agent_rocko.upstream_component_releases import _digest
    assert OptionalNativeReleases.supports('inference.maya')
    source = dict(
        schema_version=1, component_id='inference.maya', channel='stable', version='1.2.1',
        revision='b' * 40, upstream_ref='v1.2.1',
        source_url='https://github.com/mw00/project-maya/archive/' + 'b' * 40 + '.tar.gz',
        checked_at_ns=1, metadata_sha256='c' * 64,
    )
    source['resolution_sha256'] = _digest(source)
    reviewed = module.review(source, architecture='x86_64')
    assert reviewed['recipe'] == 'maya-cmake'
    assert reviewed['may_compile'] is True
    assert module.validate_review(reviewed) == reviewed


