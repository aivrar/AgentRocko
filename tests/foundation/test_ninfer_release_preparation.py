from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time

import pytest

from agent_rocko.ninfer_release_preparation import review,validate_review,snapshot
import agent_rocko.ninfer_release_preparation as module
from agent_rocko.upstream_component_releases import OptionalComponentReleaseResolver,validate_resolved_release,_digest
from .test_upstream_component_releases import Fetcher


def fixture():
    base='https://api.github.com/repos/ashalliants/ninfer-3090'
    tag='v0.16.0-rtx3090'
    name='ninfer-rtx3090-linux-x64-0.16.0-rtx3090.tar.gz'
    metadata={'tag_name':tag,'draft':False,'prerelease':False,'assets':[dict(name=name,size=123,
        digest='sha256:'+'a'*64,browser_download_url='https://github.com/ashalliants/ninfer-3090/releases/download/'+tag+'/'+name)]}
    fetch=Fetcher({base+'/releases/latest':metadata,base+'/commits/'+tag:{'sha':'b'*40},base+'/releases/tags/'+tag:metadata})
    source=OptionalComponentReleaseResolver(fetcher=fetch,clock=lambda:1).resolve('inference.ninfer-3090')
    return source,metadata,fetch


def test_current_ninfer_uses_the_separately_published_linux_channel_and_freezes_asset():
    source,_,fetch=fixture()
    assert '/ashalliants/ninfer-3090/' in source['source_url']
    value=review(source,architecture='x86_64',fetcher=fetch)
    assert value['recipe']=='ninfer-linux-asset' and not value['may_compile']
    assert validate_review(value)==value
    wrong=deepcopy(value);wrong['asset']['url']=wrong['asset']['url'].replace('linux-x64','windows-x64')
    with pytest.raises(ValueError):validate_review(wrong)


def test_previous_windows_fork_resolution_stays_valid_but_arbitrary_repo_does_not():
    source,_,_=fixture()
    source['source_url']=source['source_url'].replace('ashalliants','Don-Chad')
    source['resolution_sha256']=_digest({k:v for k,v in source.items() if k!='resolution_sha256'})
    assert validate_resolved_release(source)==source
    source['source_url']=source['source_url'].replace('Don-Chad','unrelated')
    source['resolution_sha256']=_digest({k:v for k,v in source.items() if k!='resolution_sha256'})
    with pytest.raises(ValueError):validate_resolved_release(source)


def test_windows_only_asset_does_not_become_a_linux_install_offer():
    source,metadata,_=fixture()
    metadata['assets'][0]['name']=metadata['assets'][0]['name'].replace('linux-x64','windows-x64')
    with pytest.raises(ValueError,match='Linux archive'):
        review(source,architecture='x86_64',fetcher=type('Fetch',(),{'fetch':lambda *a,**k:json.dumps(metadata).encode()})())


def test_native_snapshot_keeps_required_payloads_and_excludes_weights(tmp_path):
    tree=tmp_path/'source';tree.mkdir()
    for name,data in [('bin/ninfer-serve',b'native-binary'),('lib/libcublas.so.12',b'library'),
            ('models/model.gguf',b'not a runtime file'),('LICENSE.txt',b'license')]:
        path=tree/name;path.parent.mkdir(exist_ok=True);path.write_bytes(data)
    output=tmp_path/'native.tar.gz'
    rows=snapshot(tree,output,help_output=b'known help',cancelled=lambda:False,deadline=time.monotonic()+30)
    names={r['install_path'] for r in rows}
    assert {'bin/ninfer','bin/ninfer.real','bin/libcublas.so.12'}<=names
    assert not any('gguf' in v for v in names)
    assert all(len(r['sha256'])==64 for r in rows)


def test_current_launch_keeps_admitted_limits_and_translates_only_removed_defaults():
    from agent_rocko.ninfer_launch_bridge import current_arguments
    arguments=['/models/model.ninfer','--max-context','16384','--kv-capacity','32768',
        '--max-concurrency','2','--host-kv-mib','256','--host-state-slots','2',
        '--device-state-slots','2','--max-prefill-lanes','1','--output-reservation-tokens','0']
    assert current_arguments(arguments)==['/models/model.ninfer','--max-context','16384',
        '--kv-capacity','32768','--max-concurrency','2','--host-context-mib','256','--device-state-slots','0']
    for unsupported in (['--max-prefill-lanes','3'],['--output-reservation-tokens','256'],['--host-kv-mib']):
        with pytest.raises(ValueError):current_arguments(unsupported)


@pytest.mark.parametrize('tampered',[False,True])
def test_only_verified_cuda_and_curl_rows_are_reused_not_the_previous_engine(tmp_path,monkeypatch,tampered):
    import io
    import tarfile
    artifact=tmp_path/'config/product/native-artifacts/old-runtime.tar.gz';artifact.parent.mkdir(parents=True)
    payload=b'verified CUDA support'
    row={'archive_path':'bin/libcublas.so.12','install_path':'bin/libcublas.so.12','bytes':len(payload),
        'sha256':hashlib.sha256(payload).hexdigest(),'mode':0o644}
    with tarfile.open(artifact,'w:gz') as archive:
        for name,data in [('bin/libcublas.so.12',b'x'*len(payload) if tampered else payload),('bin/ninfer.real',b'old engine')]:
            member=tarfile.TarInfo(name);member.size=len(data);archive.addfile(member,io.BytesIO(data))
    base={'artifact':{'file_name':artifact.name,'bytes':artifact.stat().st_size}}
    monkeypatch.setattr(module,'library_support',lambda:(base,[row],'support-identity'))
    monkeypatch.setattr(module,'resolve_product_source_root',lambda:tmp_path)
    target=tmp_path/'new';target.mkdir()
    if tampered:
        with pytest.raises(ValueError,match='integrity'):module.retain_library_support(target,cancelled=lambda:False,deadline=time.monotonic()+30)
    else:
        assert module.retain_library_support(target,cancelled=lambda:False,deadline=time.monotonic()+30)=='support-identity'
        assert (target/'bin/libcublas.so.12').read_bytes()==payload
    assert not (target/'bin/ninfer.real').exists()
