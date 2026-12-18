from copy import deepcopy
import json

import pytest

from agent_rocko.strata_release_preparation import component_review, validate_component_review
from agent_rocko.upstream_component_releases import _digest


def publisher():
    source = {'schema_version': 1, 'component_id': 'inference.strata', 'channel': 'stable', 'version': '0.2.0-beta',
        'revision': 'a' * 40, 'upstream_ref': 'v0.2.0-beta',
        'source_url': 'https://github.com/Niko1221/Strata/archive/' + 'a' * 40 + '.tar.gz',
        'checked_at_ns': 1, 'metadata_sha256': 'b' * 64}
    source['resolution_sha256'] = _digest(source)
    names = ['strata-engine-0.1.45.3-linux-x86_64-cuda-cuda13.tar.gz',
        'strata-control-0.1.45.3-linux-x86_64.tar.gz', 'Strata-0.2.0-beta-linux-nvidia-cuda13.AppImage', 'install.sh']
    metadata = {'tag_name': source['upstream_ref'], 'draft': False, 'prerelease': False, 'assets': [
        {'name': name, 'browser_download_url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.0-beta/' + name,
            'size': 100, 'digest': 'sha256:' + 'c' * 64} for name in names]}
    return source, metadata


def test_strata_component_selection_keeps_the_matching_headless_pair_and_frozen_hashes():
    source, metadata = publisher()
    calls = []
    class Fetcher:
        def fetch(self, url, **kwargs):
            calls.append(url)
            return json.dumps(metadata).encode()
    review = component_review(source, architecture='x86_64', fetcher=Fetcher())
    assert len(calls) == 1
    assert review['component_version'] == '0.1.45.3'
    assert review['control_version'] == '0.1.45.3'
    assert review['release']['version'] == '0.2.0-beta'
    assert review['control_asset']['url'].endswith('strata-control-0.1.45.3-linux-x86_64.tar.gz')
    assert review['asset']['url'].endswith('-cuda-cuda13.tar.gz')
    assert validate_component_review(json.loads(json.dumps(review))) == review
    modified = deepcopy(review)
    modified['control_asset']['url'] = modified['control_asset']['url'].replace('0.1.45.3', '0.1.45.2')
    with pytest.raises(ValueError, match='exact reviewed'):
        validate_component_review(modified)


def test_strata_accepts_independent_publisher_versions_but_keeps_both_exact():
    source, metadata = publisher()
    control = metadata['assets'][1]
    control['name'] = control['name'].replace('0.1.45.3', '0.1.49.1')
    control['browser_download_url'] = control['browser_download_url'].replace('0.1.45.3', '0.1.49.1')
    class Fetcher:
        def fetch(self, *args, **kwargs): return json.dumps(metadata).encode()
    review = component_review(source, architecture='x86_64', fetcher=Fetcher())
    assert review['component_version'] == '0.1.45.3'
    assert review['control_version'] == '0.1.49.1'
    assert validate_component_review(review) == review
    for value in [None, 'bad', '0.1.49.2']:
        changed = deepcopy(review); changed['control_version'] = value
        with pytest.raises(ValueError): validate_component_review(changed)
    del review['control_version']
    with pytest.raises(ValueError): validate_component_review(review)


def test_strata_legacy_review_without_control_version_keeps_same_version_semantics():
    source, metadata = publisher()
    class Fetcher:
        def fetch(self, *args, **kwargs): return json.dumps(metadata).encode()
    review = component_review(source, architecture='x86_64', fetcher=Fetcher())
    del review['control_version']
    assert validate_component_review(review) == review


def test_known_hybrid_cgroup_engine_gets_a_bound_native_build_review(monkeypatch):
    from agent_rocko import strata_native_preparation as native
    from agent_rocko.python_release_preparation import python_source_identity
    source,metadata=publisher()
    metadata['assets'][0]['digest']='sha256:'+native.ENGINE_SHA256
    monkeypatch.setattr(native,'detected_architectures',lambda:'86')
    monkeypatch.setattr(native,'identity',lambda:'a'*64)
    class Fetcher:
        def fetch(self,*a,**k):return json.dumps(metadata).encode()
    review=component_review(source,architecture='x86_64',fetcher=Fetcher())
    assert review['may_compile'] is True
    assert review['native_build']['revision']==native.REVISION
    assert review['expanded_bytes_upper_bound']==12*1024**3
    original=python_source_identity(review)
    changed=deepcopy(review);changed['native_build']['cuda_architectures']='89'
    assert python_source_identity(changed)!=original
    for changed in [dict(review,may_compile=False),dict(review,native_build=None)]:
        with pytest.raises(ValueError):validate_component_review(changed)
    changed=deepcopy(review);changed['asset']['sha256']='d'*64
    with pytest.raises(ValueError,match='exact publisher'):validate_component_review(changed)


@pytest.mark.parametrize('change', ['no-control', 'no-digest', 'desktop-only', 'foreign-host', 'duplicate', 'two-controls', 'two-engines'])
def test_strata_never_uses_an_installer_or_unmatched_component(change):
    source, metadata = publisher()
    if change == 'no-control': metadata['assets'].pop(1)
    elif change == 'no-digest': metadata['assets'][0]['digest'] = None
    elif change == 'desktop-only': metadata['assets'] = metadata['assets'][2:]
    elif change == 'foreign-host': metadata['assets'][0]['browser_download_url'] = 'https://example.org/engine.tar.gz'
    elif change == 'duplicate': metadata['assets'].append(deepcopy(metadata['assets'][0]))
    elif change in {'two-controls', 'two-engines'}:
        item = deepcopy(metadata['assets'][1 if change == 'two-controls' else 0])
        item['name'] = item['name'].replace('0.1.45.3', '0.1.45.4')
        item['browser_download_url'] = item['browser_download_url'].replace('0.1.45.3', '0.1.45.4')
        metadata['assets'].append(item)
    class Fetcher:
        def fetch(self, *args, **kwargs): return json.dumps(metadata).encode()
    with pytest.raises(ValueError):
        component_review(source, architecture='x86_64', fetcher=Fetcher())


def test_strata_prepared_identity_binds_both_publisher_components_and_owned_adapter():
    from agent_rocko.python_release_preparation import python_source_identity, validate_current_preparation_review
    source, metadata = publisher()
    class Fetcher:
        def fetch(self, *a, **k): return json.dumps(metadata).encode()
    review=component_review(source,architecture='x86_64',fetcher=Fetcher())
    assert validate_current_preparation_review(review)==review
    identity=python_source_identity(review)
    for change in ('asset','control_asset','adapter_sha256'):
        other=deepcopy(review)
        if change=='adapter_sha256':other[change]='d'*64
        else:other[change]['sha256']='d'*64
        assert python_source_identity(other)!=identity


def component_fixture(tmp_path, *, python_version='3.12.15', control_version='0.1.45.3', link=False):
    import hashlib
    import io
    import tarfile
    from pathlib import Path
    source,metadata=publisher()
    metadata['assets'][1]['name']=metadata['assets'][1]['name'].replace('0.1.45.3',control_version)
    metadata['assets'][1]['browser_download_url']=metadata['assets'][1]['browser_download_url'].replace('0.1.45.3',control_version)
    files={'strata':b'engine','libcublas.so.13':b'blas','libcublasLt.so.13':b'blasLt','libcudart.so.13':b'cuda'}
    manifest={'schema_version':2,'id':'strata-engine','version':'0.1.45.3','platform':'linux-x86_64',
        'backend':'cuda','variant':'cuda13','entrypoint':'strata','files':[
            {'path':n,'bytes':len(v),'sha256':hashlib.sha256(v).hexdigest()} for n,v in files.items()]}
    bundle={'schema_version':1,'component':'strata-control','version':control_version,'target':'linux-x86_64',
        'acquires_at_runtime':False,'python':{'version':python_version},'installed':{'numpy':'2.5.3','pip':'26.2.1'}}
    archives={}
    for name,members in [('control',{'BUNDLE.json':json.dumps(bundle).encode(),'python/bin/python3.12':b'interpreter',
            'python/lib/python3.12/site-packages/ambient.py':b'must not be copied','serve/server.py':b'control',
            'setup.py':('LLAMA_CPP_COMMIT = "'+'f'*40+'"\n').encode()}),
            ('engine',files|{'engine-component.json':json.dumps(manifest).encode()})]:
        path=tmp_path/(name+'.tar.gz')
        with tarfile.open(path,'w:gz') as archive:
            for n,v in members.items():
                row=tarfile.TarInfo(n);row.size=len(v);archive.addfile(row,io.BytesIO(v))
            if link and name=='control':
                row=tarfile.TarInfo('python/bin/python3');row.type=tarfile.SYMTYPE;row.linkname='python3.12';archive.addfile(row)
        index=1 if name=='control' else 0
        metadata['assets'][index].update(size=path.stat().st_size,digest='sha256:'+hashlib.sha256(path.read_bytes()).hexdigest())
        archives[metadata['assets'][index]['browser_download_url']]=path
    gguf=tmp_path/'gguf.tar.gz'
    with tarfile.open(gguf,'w:gz') as archive:
        for n,v in {'llama/gguf-py/gguf/__init__.py':b'# exact helper','llama/LICENSE':b'MIT'}.items():
            row=tarfile.TarInfo(n);row.size=len(v);archive.addfile(row,io.BytesIO(v))
    archives['https://github.com/ggml-org/llama.cpp/archive/'+'f'*40+'.tar.gz']=gguf
    class Fetcher:
        def fetch(self,*a,**k):return json.dumps(metadata).encode()
    review=component_review(source,architecture='x86_64',fetcher=Fetcher())
    calls=[]
    def download(url,path,**options):
        calls.append(url);path.write_bytes(archives[url].read_bytes())
        if 'expected_bytes' in options:assert path.stat().st_size==options['expected_bytes']
        if 'expected_sha256' in options:assert hashlib.sha256(path.read_bytes()).hexdigest()==options['expected_sha256']
    work=tmp_path/'work';work.mkdir();(work/'inputs').mkdir()
    return review,work,download,calls


def test_strata_unsupported_control_abi_refuses_before_the_larger_engine_download(tmp_path):
    import time
    from agent_rocko.strata_release_preparation import component_inputs
    review,work,download,calls=component_fixture(tmp_path,python_version='3.13.1')
    with pytest.raises(ValueError,match='interpreter or dependency'):
        component_inputs(review,work,downloader=download,cancelled=lambda:False,deadline=time.monotonic()+30,progress=lambda **k:None)
    assert calls==[review['control_asset']['url']]


@pytest.mark.skipif(__import__('os').name!='posix',reason='publisher archive uses POSIX file links')
def test_strata_keeps_internal_interpreter_links_as_regular_bytes_and_replaces_vendor_packages(tmp_path):
    import time
    import tarfile
    from agent_rocko.strata_release_preparation import component_inputs
    review,work,download,calls=component_fixture(tmp_path,link=True)
    result=component_inputs(review,work,downloader=download,cancelled=lambda:False,deadline=time.monotonic()+30,progress=lambda **k:None)
    with tarfile.open(result['python_archive']) as archive:
        assert archive.extractfile('python/bin/python3').read()==b'interpreter'
        assert archive.getmember('python/bin/python3').isfile()
        assert not any('site-packages' in name for name in archive.getnames())
    assert result['python_version']=='3.12.15'
    assert 'numpy==2.5.3' in result['requirements'] and 'jsonschema' in result['requirements']
    assert result['normalization']['vendor_site_packages_replaced_with_locked_wheels']


def test_strata_normalization_verifies_and_records_separate_engine_and_control_versions(tmp_path):
    import time
    import tarfile
    from agent_rocko.strata_release_preparation import component_inputs
    review,work,download,calls=component_fixture(tmp_path,control_version='0.1.49.1')
    result=component_inputs(review,work,downloader=download,cancelled=lambda:False,deadline=time.monotonic()+30,progress=lambda **k:None)
    assert result['normalization']['engine_version']=='0.1.45.3'
    assert result['normalization']['control_version']=='0.1.49.1'
    with tarfile.open(result['support_archive']) as archive:
        release=json.load(archive.extractfile('strata/release.json'))
    assert release['component_version']=='0.1.45.3' and release['control_version']=='0.1.49.1'


@pytest.mark.skipif(__import__('os').name!='posix',reason='Strata launcher is Linux-only')
@pytest.mark.parametrize('control_version', [None, '0.1.49.1'])
def test_strata_actual_version_entrypoint_accepts_legacy_and_split_metadata(tmp_path, control_version):
    from pathlib import Path
    import subprocess
    import sys
    from agent_rocko import strata_runtime_support
    launcher=tmp_path/'launcher.py'
    launcher.write_bytes(Path(strata_runtime_support.__file__).read_bytes())
    release={'schema_version':1,'release_version':'0.2.4','component_version':'0.1.48'}
    if control_version is not None: release['control_version']=control_version
    (tmp_path/'release.json').write_text(json.dumps(release))
    result=subprocess.run([sys.executable,'-I','-B',str(launcher),'--version'],capture_output=True,text=True,timeout=10)
    assert result.returncode==0, result.stderr
    assert result.stdout.strip()=='AR Strata 0.2.4 (engine 0.1.48'+(', control '+control_version if control_version else '')+')'


def test_strata_failed_entrypoint_probe_prevents_following_checks(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.strata_release_preparation import probe_installed_components
    calls=[]
    def run(*args,**kwargs):
        calls.append(args)
        return SimpleNamespace(status='failed',returncode=1,as_dict=lambda:{'failed':True})
    with pytest.raises(RuntimeError,match='previous runtime remains selected'):
        probe_installed_components(tmp_path,SimpleNamespace(run=run),timeout_seconds=30)
    assert len(calls)==1 and calls[0][1][-1]=='--version'


@pytest.mark.skipif(__import__('os').name!='posix',reason='Strata launcher is Linux-only')
@pytest.mark.parametrize('log_kind',['append','pipe','nonappend'])
def test_actual_adapter_preserves_bounded_native_startup_diagnostics_and_aligned_timeout(tmp_path,monkeypatch,log_kind):
    import os
    import stat
    from types import SimpleNamespace
    from agent_rocko import strata_runtime_support as adapter
    state=tmp_path/'state';state.mkdir()
    monkeypatch.setattr(adapter.os,'fstat',lambda fd:SimpleNamespace(st_mode=stat.S_IFIFO if log_kind=='pipe' else stat.S_IFREG))
    monkeypatch.setattr(adapter.fcntl,'fcntl',lambda *a:0 if log_kind=='nonappend' else os.O_APPEND)
    argv=['launcher']
    text={'native':str(tmp_path/'target'),'companion':str(tmp_path/'companion'),'native-name':'model-00001-of-00002.gguf',
        'source-identity':'a'*64,'prepared-cache':str(tmp_path/'cache'),'state':str(state),'host':'127.0.0.1',
        'model-id':'test-strata','reasoning-effort':'none'}
    numbers={'port':18552,'context':16384,'ram-budget-mib':28672,'vram-budget-mib':22528,'threads':4,
        'gpu-reserve-mib':2048,'prefill':0,'speculation':0,'reasoning-budget':1024}
    for key,value in (text|numbers).items():argv.extend(['--'+key,str(value)])
    monkeypatch.setattr(adapter.sys,'argv',argv)
    monkeypatch.setattr(adapter.signal,'signal',lambda *a:None)
    monkeypatch.setattr(adapter,'hardware',lambda *a:24576)
    monkeypatch.setattr(adapter,'prepare',lambda *a,**k:tmp_path/'prepared')
    for name in ['LD_LIBRARY_PATH','STRATA_ROUTE_TAIL_SKIP','STRATA_UNBUFFERED_LOAD','STRATA_EVICT_VRAM_PAGE_CACHE','STRATA_RESIDENT_PIN','STRATA_DROP_CACHE_ON_EXIT','STRATA_ENGINE_READY_S','VLLM_PLUGINS']:
        monkeypatch.setenv(name,adapter.os.environ.get(name,'fixture-before'))
    captured=[]
    def serve(*a,**k):
        captured.append(json.loads((state/'strata-config.json').read_text()))
        assert adapter.os.environ['STRATA_ENGINE_READY_S']=='1500'
        assert adapter.os.environ['STRATA_EVICT_VRAM_PAGE_CACHE']=='1'
    monkeypatch.setattr(adapter.runpy,'run_path',serve)
    if log_kind!='append':
        with pytest.raises(ValueError,match='AR-owned append log'):adapter.main()
        assert not captured
    else:
        adapter.main();cfg=captured[0]
        assert cfg['engine_ready_s']==1500 and cfg['engine_silence_s']==300
        assert cfg['log']=='/proc/self/fd/2' and not cfg['open_browser']


@pytest.mark.skipif(__import__('os').name!='posix',reason='Strata proc log is Linux-only')
def test_native_log_reopen_uses_the_same_worker_owned_append_file(tmp_path):
    import subprocess
    import sys
    log=tmp_path/'worker.log'
    script="""import os,subprocess,sys
print('controller',file=sys.stderr,flush=True)
with open('/proc/self/fd/2','a') as native:
    subprocess.run([sys.executable,'-c',"import sys;print('native progress',file=sys.stderr)"],stderr=native,check=True)
with open('/proc/self/fd/2','rb') as tail:
    assert b'native progress' in tail.read()
"""
    with log.open('ab') as output:
        result=subprocess.run([sys.executable,'-I','-B','-c',script],stderr=output,timeout=10)
    assert result.returncode==0 and log.read_text().splitlines()==['controller','native progress']


def feed_publisher(*, engine_prerelease=False):
    import hashlib
    source = {'schema_version': 1, 'component_id': 'inference.strata', 'channel': 'stable', 'version': '0.2.28',
        'revision': 'a' * 40, 'upstream_ref': 'v0.2.28',
        'source_url': 'https://github.com/Niko1221/Strata/archive/' + 'a' * 40 + '.tar.gz',
        'checked_at_ns': 1, 'metadata_sha256': 'b' * 64}
    source['resolution_sha256'] = _digest(source)
    control_sha = '1' * 64
    engine_sha = '2' * 64
    cuda12_sha = '3' * 64
    engine_url = 'https://github.com/Niko1221/Strata/releases/download/v0.2.25/strata-engine-0.1.73-linux-x86_64-cuda-cuda13.tar.gz'
    cuda12_url = 'https://github.com/Niko1221/Strata/releases/download/v0.2.25/strata-engine-0.1.73-linux-x86_64-cuda-cuda12.tar.gz'
    feed = {
        'schema_version': 1,
        'control': {
            'version': '0.1.75.2',
            'packages': [
                {'platform': 'macos-arm64', 'url': 'strata-control-0.1.75.2-macos-arm64.tar.gz', 'sha256': '9' * 64, 'size': 400},
                {'platform': 'linux-x86_64', 'url': 'strata-control-0.1.75.2-linux-x86_64.tar.gz', 'sha256': control_sha, 'size': 500},
            ],
        },
        'engine': {
            'packages': [
                {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda12', 'version': '0.1.73',
                 'url': cuda12_url, 'sha256': cuda12_sha, 'size': 900},
                {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'version': '0.1.73',
                 'url': engine_url, 'sha256': engine_sha, 'size': 800},
            ],
        },
    }
    raw_feed = json.dumps(feed).encode()
    release_28 = {
        'tag_name': 'v0.2.28', 'draft': False, 'prerelease': False,
        'assets': [
            {'name': 'strata-control-0.1.75.0-linux-x86_64.tar.gz',
             'browser_download_url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-control-0.1.75.0-linux-x86_64.tar.gz',
             'size': 480, 'digest': 'sha256:' + '4' * 64},
            {'name': 'strata-control-0.1.75.1-linux-x86_64.tar.gz',
             'browser_download_url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-control-0.1.75.1-linux-x86_64.tar.gz',
             'size': 490, 'digest': 'sha256:' + '5' * 64},
            {'name': 'strata-control-0.1.75.2-linux-x86_64.tar.gz',
             'browser_download_url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-control-0.1.75.2-linux-x86_64.tar.gz',
             'size': 500, 'digest': 'sha256:' + control_sha},
            {'name': 'strata-feed.json',
             'browser_download_url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-feed.json',
             'size': len(raw_feed), 'digest': 'sha256:' + hashlib.sha256(raw_feed).hexdigest()},
        ],
    }
    release_25 = {
        'tag_name': 'v0.2.25', 'draft': False, 'prerelease': engine_prerelease,
        'assets': [
            {'name': 'strata-engine-0.1.73-linux-x86_64-cuda-cuda13.tar.gz',
             'browser_download_url': engine_url, 'size': 800, 'digest': 'sha256:' + engine_sha},
            {'name': 'strata-engine-0.1.73-linux-x86_64-cuda-cuda12.tar.gz',
             'browser_download_url': cuda12_url, 'size': 900, 'digest': 'sha256:' + cuda12_sha},
        ],
    }
    return source, release_28, release_25, feed, raw_feed


def test_strata_feed_selects_exact_control_and_cross_tag_cuda13_engine():
    from agent_rocko.python_release_preparation import python_source_identity, validate_current_preparation_review
    source, release_28, release_25, _, raw_feed = feed_publisher()
    responses = {
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.28': release_28,
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.25': release_25,
    }
    fetched, feed_urls = [], []
    class Fetcher:
        def fetch(self, url, **kwargs):
            fetched.append(url)
            return json.dumps(responses[url]).encode()
    def feed_reader(url):
        feed_urls.append(url)
        return raw_feed
    review = component_review(source, architecture='x86_64', fetcher=Fetcher(), feed_reader=feed_reader)
    assert fetched == [
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.28',
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.25',
    ]
    assert feed_urls == ['https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-feed.json']
    assert review['component_version'] == '0.1.73'
    assert review['control_version'] == '0.1.75.2'
    assert review['asset']['release_ref'] == 'v0.2.25'
    assert review['control_asset']['release_ref'] == 'v0.2.28'
    assert review['asset']['sha256'] == '2' * 64
    assert review['control_asset']['sha256'] == '1' * 64
    assert validate_component_review(json.loads(json.dumps(review))) == review
    assert validate_current_preparation_review(review) == review
    identity = python_source_identity(review)
    tampered = deepcopy(review)
    tampered['asset']['sha256'] = 'f' * 64
    assert python_source_identity(tampered) != identity
    prerelease_tampered = deepcopy(review)
    prerelease_tampered['asset']['release_prerelease'] = True
    with pytest.raises(ValueError, match='exact reviewed'):
        validate_component_review(prerelease_tampered)


@pytest.mark.parametrize('tamper', [
    'feed-digest',
    'engine-sha256',
    'foreign-engine-host',
    'foreign-control-host',
    'prerelease-engine',
])
def test_strata_feed_rejects_tampered_digest_mismatched_hash_foreign_host_and_prerelease_engine(tamper):
    import hashlib
    source, release_28, release_25, feed, raw_feed = feed_publisher(
        engine_prerelease=(tamper == 'prerelease-engine'),
    )
    if tamper == 'engine-sha256':
        feed['engine']['packages'][1]['sha256'] = 'f' * 64
        raw_feed = json.dumps(feed).encode()
        release_28['assets'][-1].update(size=len(raw_feed), digest='sha256:' + hashlib.sha256(raw_feed).hexdigest())
    elif tamper == 'foreign-engine-host':
        feed['engine']['packages'][1]['url'] = 'https://evil.example.org/strata-engine-0.1.73-linux-x86_64-cuda-cuda13.tar.gz'
        raw_feed = json.dumps(feed).encode()
        release_28['assets'][-1].update(size=len(raw_feed), digest='sha256:' + hashlib.sha256(raw_feed).hexdigest())
    elif tamper == 'foreign-control-host':
        feed['control']['packages'][1]['url'] = 'https://evil.example.org/strata-control-0.1.75.2-linux-x86_64.tar.gz'
        raw_feed = json.dumps(feed).encode()
        release_28['assets'][-1].update(size=len(raw_feed), digest='sha256:' + hashlib.sha256(raw_feed).hexdigest())
    responses = {
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.28': release_28,
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/v0.2.25': release_25,
    }
    class Fetcher:
        def fetch(self, url, **kwargs):
            return json.dumps(responses[url]).encode()
    returned_feed = (raw_feed[:-1] + b' ') if tamper == 'feed-digest' else raw_feed
    with pytest.raises(ValueError):
        component_review(source, architecture='x86_64', fetcher=Fetcher(), feed_reader=lambda url: returned_feed)


def test_strata_0173_engine_manifest_without_variant_and_with_license_subdir(tmp_path):
    import hashlib
    import io
    import tarfile
    import time
    from agent_rocko.strata_release_preparation import component_inputs
    source, metadata = publisher()
    files = {
        'strata': b'engine',
        'strata-split-2-sm86': b'split',
        'libcublas.so.13': b'blas',
        'libcublasLt.so.13': b'blasLt',
        'libcudart.so.13': b'cuda',
        'licenses/nvidia-cuda-runtime.txt': b'NVIDIA license',
    }
    manifest = {
        'schema_version': 2,
        'id': 'strata-engine',
        'version': '0.1.45.3',
        'platform': 'linux-x86_64',
        'backend': 'cuda',
        'build_id': '5fc48465d8f7+cuda13.0',
        'entrypoint': 'strata',
        'files': [{'path': n, 'bytes': len(v), 'sha256': hashlib.sha256(v).hexdigest()} for n, v in files.items()],
    }
    bundle = {
        'schema_version': 1, 'component': 'strata-control', 'version': '0.1.45.3', 'target': 'linux-x86_64',
        'acquires_at_runtime': False, 'python': {'version': '3.12.15'}, 'installed': {'numpy': '2.5.3', 'pip': '26.2.1'},
    }
    archives = {}
    for name, members in [
        ('control', {'BUNDLE.json': json.dumps(bundle).encode(), 'python/bin/python3.12': b'interpreter',
                     'serve/server.py': b'control', 'setup.py': ('LLAMA_CPP_COMMIT = "' + 'f' * 40 + '"\n').encode()}),
        ('engine', files | {'engine-component.json': json.dumps(manifest).encode()}),
    ]:
        path = tmp_path / (name + '.tar.gz')
        with tarfile.open(path, 'w:gz') as archive:
            for n, v in members.items():
                row = tarfile.TarInfo(n); row.size = len(v); archive.addfile(row, io.BytesIO(v))
        index = 1 if name == 'control' else 0
        metadata['assets'][index].update(size=path.stat().st_size, digest='sha256:' + hashlib.sha256(path.read_bytes()).hexdigest())
        archives[metadata['assets'][index]['browser_download_url']] = path
    gguf = tmp_path / 'gguf.tar.gz'
    with tarfile.open(gguf, 'w:gz') as archive:
        for n, v in {'llama/gguf-py/gguf/__init__.py': b'# helper', 'llama/LICENSE': b'MIT'}.items():
            row = tarfile.TarInfo(n); row.size = len(v); archive.addfile(row, io.BytesIO(v))
    archives['https://github.com/ggml-org/llama.cpp/archive/' + 'f' * 40 + '.tar.gz'] = gguf
    class Fetcher:
        def fetch(self, *a, **k): return json.dumps(metadata).encode()
    review = component_review(source, architecture='x86_64', fetcher=Fetcher())
    work = tmp_path / 'work'; work.mkdir(); (work / 'inputs').mkdir()
    def download(url, path, **options):
        path.write_bytes(archives[url].read_bytes())
    result = component_inputs(review, work, downloader=download, cancelled=lambda: False, deadline=time.monotonic() + 30, progress=lambda **k: None)
    with tarfile.open(result['support_archive']) as archive:
        names = set(archive.getnames())
        assert 'strata/native/licenses/nvidia-cuda-runtime.txt' in names
        assert archive.getmember('strata/native/strata-split-2-sm86').mode & 0o111


def test_strata_version_probe_env_allowlist_and_rejection(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko import optional_native_installation as oni

    runner = object.__new__(oni.ParentOwnedPreparationRunner)
    runner.receipt = SimpleNamespace(lease_id='lease-1', fencing_token=1)
    runner.root = tmp_path / 'logs'
    runner.root.mkdir()
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    env = {
        'LD_LIBRARY_PATH': str(runtime / 'strata/native/lib'),
        'CUDA_VISIBLE_DEVICES': '',
        'STRATA_GGUF_PY': str(runtime / 'strata/source/third_party/llama.cpp/gguf-py'),
    }
    launched = []

    class FakeProc:
        def __init__(self, args, **kwargs):
            launched.append(args)
            self.returncode = 0
        def poll(self):
            return 0
        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(oni.subprocess, 'Popen', FakeProc)
    res = runner.run(
        'help-probe',
        [str(runtime / 'strata/native/strata'), '--version'],
        cwd=runtime,
        timeout_seconds=10,
        environment_overrides=env,
    )
    assert res.returncode == 0
    assert launched == [[str(runtime / 'strata/native/strata'), '--version']]

    with pytest.raises(ValueError, match='arbitrary process environment'):
        runner.run(
            'help-probe',
            [str(runtime / 'strata/native/strata'), '--other'],
            cwd=runtime,
            timeout_seconds=10,
            environment_overrides=env,
        )

    res_q4 = runner.run(
        'help-probe',
        [str(runtime / 'strata/native/strata-q4-lite'), '--version'],
        cwd=runtime,
        timeout_seconds=10,
        environment_overrides=env,
    )
    assert res_q4.returncode == 0
    assert launched[-1] == [str(runtime / 'strata/native/strata-q4-lite'), '--version']


def test_strata_feed_prefers_q4_lite_shape_engine_and_probes_both_binaries(tmp_path):
    import hashlib
    import io
    import tarfile
    import time
    from types import SimpleNamespace
    from agent_rocko.strata_release_preparation import component_inputs, probe_installed_components

    source = {
        'schema_version': 1, 'component_id': 'inference.strata', 'channel': 'stable', 'version': '0.2.28',
        'revision': 'a' * 40, 'upstream_ref': 'v0.2.28',
        'source_url': 'https://github.com/Niko1221/Strata/archive/' + 'a' * 40 + '.tar.gz',
        'checked_at_ns': 1, 'metadata_sha256': 'b' * 64,
    }
    source['resolution_sha256'] = _digest(source)
    q4_files = {
        'strata': b'engine', 'strata-q4-lite': b'q4-lite-engine', 'strata-vision': b'vision',
        'libcublas.so.13': b'blas', 'libcublasLt.so.13': b'blasLt', 'libcudart.so.13': b'cuda',
    }
    q4_manifest = {
        'schema_version': 2, 'id': 'strata-q4-lite', 'version': '0.1.75.1', 'platform': 'linux-x86_64',
        'backend': 'cuda', 'variant': 'cuda13', 'entrypoint': 'strata', 'shape': 'q4_lite',
        'files': [{'path': n, 'bytes': len(v), 'sha256': hashlib.sha256(v).hexdigest()} for n, v in q4_files.items()],
    }
    bundle = {
        'schema_version': 1, 'component': 'strata-control', 'version': '0.1.75.2', 'target': 'linux-x86_64',
        'acquires_at_runtime': False, 'python': {'version': '3.12.15'}, 'installed': {'numpy': '2.5.3'},
    }
    archives = {}
    q4_path = tmp_path / 'q4.tar.gz'
    with tarfile.open(q4_path, 'w:gz') as ar:
        for n, v in (q4_files | {'engine-component.json': json.dumps(q4_manifest).encode()}).items():
            row = tarfile.TarInfo(n); row.size = len(v); ar.addfile(row, io.BytesIO(v))
    ctrl_path = tmp_path / 'ctrl.tar.gz'
    with tarfile.open(ctrl_path, 'w:gz') as ar:
        for n, v in {
            'BUNDLE.json': json.dumps(bundle).encode(), 'python/bin/python3.12': b'py',
            'serve/server.py': b'srv', 'setup.py': ('LLAMA_CPP_COMMIT = "' + 'f' * 40 + '"\n').encode(),
        }.items():
            row = tarfile.TarInfo(n); row.size = len(v); ar.addfile(row, io.BytesIO(v))
    gguf_path = tmp_path / 'gguf.tar.gz'
    with tarfile.open(gguf_path, 'w:gz') as ar:
        for n, v in {'llama/gguf-py/gguf/__init__.py': b'# gguf', 'llama/LICENSE': b'MIT'}.items():
            row = tarfile.TarInfo(n); row.size = len(v); ar.addfile(row, io.BytesIO(v))

    q4_sha = hashlib.sha256(q4_path.read_bytes()).hexdigest()
    ctrl_sha = hashlib.sha256(ctrl_path.read_bytes()).hexdigest()
    q4_name = 'strata-q4-lite-0.1.75.1-linux-x86_64-cuda-cuda13.tar.gz'
    ctrl_name = 'strata-control-0.1.75.2-linux-x86_64.tar.gz'
    feed_bytes = json.dumps({
        'schema_version': 1,
        'control': {'version': '0.1.75.2', 'packages': [
            {'platform': 'linux-x86_64', 'version': '0.1.75.2', 'url': ctrl_name, 'sha256': ctrl_sha, 'size': ctrl_path.stat().st_size},
        ]},
        'engine': {'packages': [
            {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'version': '0.1.73',
             'url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.25/strata-engine-0.1.73-linux-x86_64-cuda-cuda13.tar.gz',
             'sha256': '1' * 64, 'size': 100},
        ]},
        'shape_engines': {'packages': [
            {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'shape': 'q4_lite', 'version': '0.1.75.1',
             'url': q4_name, 'sha256': q4_sha, 'size': q4_path.stat().st_size},
        ]},
    }).encode()
    feed_sha = hashlib.sha256(feed_bytes).hexdigest()
    base_dl = 'https://github.com/Niko1221/Strata/releases/download/v0.2.28/'
    metadata = {
        'tag_name': 'v0.2.28', 'draft': False, 'prerelease': False,
        'assets': [
            {'name': 'strata-feed.json', 'browser_download_url': base_dl + 'strata-feed.json', 'size': len(feed_bytes), 'digest': 'sha256:' + feed_sha},
            {'name': ctrl_name, 'browser_download_url': base_dl + ctrl_name, 'size': ctrl_path.stat().st_size, 'digest': 'sha256:' + ctrl_sha},
            {'name': q4_name, 'browser_download_url': base_dl + q4_name, 'size': q4_path.stat().st_size, 'digest': 'sha256:' + q4_sha},
        ],
    }
    archives[base_dl + ctrl_name] = ctrl_path
    archives[base_dl + q4_name] = q4_path
    archives['https://github.com/ggml-org/llama.cpp/archive/' + 'f' * 40 + '.tar.gz'] = gguf_path

    class Fetcher:
        def fetch(self, url, **kwargs):
            return json.dumps(metadata).encode()

    review = component_review(source, architecture='x86_64', fetcher=Fetcher(), feed_reader=lambda url: feed_bytes)
    assert review['component_version'] == '0.1.75.1'
    assert review['control_version'] == '0.1.75.2'
    assert review['asset']['url'].endswith(q4_name)
    assert validate_component_review(review) == review

    work = tmp_path / 'work'; work.mkdir(); (work / 'inputs').mkdir()
    result = component_inputs(
        review, work,
        downloader=lambda url, path, **kw: path.write_bytes(archives[url].read_bytes()),
        cancelled=lambda: False, deadline=time.monotonic() + 30, progress=lambda **k: None,
    )
    with tarfile.open(result['support_archive']) as ar:
        assert ar.getmember('strata/native/strata-q4-lite').mode & 0o111
        assert ar.getmember('strata/native/strata').mode & 0o111

    rt = tmp_path / 'rt'
    (rt / 'strata/native').mkdir(parents=True)
    (rt / 'strata/native/strata').write_bytes(b'x')
    (rt / 'strata/native/strata-q4-lite').write_bytes(b'x')
    probed = []
    def fake_run(phase, cmd, **kwargs):
        probed.append(cmd)
        return SimpleNamespace(status='completed', returncode=0, as_dict=lambda: {'cmd': cmd})
    probe_installed_components(rt, SimpleNamespace(run=fake_run), timeout_seconds=30)
    assert [str(rt / 'strata/native/strata'), '--version'] in probed
    assert [str(rt / 'strata/native/strata-q4-lite'), '--version'] in probed


def test_strata_v0233_prefers_q4_lite_when_both_assets_or_multiple_feed_rows_exist():
    source = {
        'schema_version': 1, 'component_id': 'inference.strata', 'channel': 'explicit', 'version': 'v0.2.33',
        'revision': 'a' * 40, 'upstream_ref': 'v0.2.33',
        'source_url': 'https://github.com/Niko1221/Strata/archive/' + 'a' * 40 + '.tar.gz',
        'checked_at_ns': 1, 'metadata_sha256': 'b' * 64,
    }
    source['resolution_sha256'] = _digest(source)
    base_dl = 'https://github.com/Niko1221/Strata/releases/download/v0.2.33/'
    q4_name = 'strata-q4-lite-0.1.83-linux-x86_64-cuda-cuda13.tar.gz'
    eng_name = 'strata-engine-0.1.83-linux-x86_64-cuda-cuda13.tar.gz'
    ctrl_name = 'strata-control-0.1.83-linux-x86_64.tar.gz'
    metadata = {
        'tag_name': 'v0.2.33', 'draft': False, 'prerelease': False,
        'assets': [
            {'name': eng_name, 'browser_download_url': base_dl + eng_name, 'size': 637608286, 'digest': 'sha256:' + '1' * 64},
            {'name': q4_name, 'browser_download_url': base_dl + q4_name, 'size': 555937360, 'digest': 'sha256:' + '2' * 64},
            {'name': ctrl_name, 'browser_download_url': base_dl + ctrl_name, 'size': 96812207, 'digest': 'sha256:' + '3' * 64},
        ],
    }
    class DirectFetcher:
        def fetch(self, *a, **k):
            return json.dumps(metadata).encode()
    direct_review = component_review(source, architecture='x86_64', fetcher=DirectFetcher())
    assert direct_review['asset']['url'].endswith(q4_name)
    assert direct_review['component_version'] == '0.1.83'
    assert validate_component_review(direct_review) == direct_review

    # Also verify strata-feed.json with legacy 0.1.79 + current 0.1.83 q4_lite rows selects 0.1.83.
    import hashlib
    feed_bytes = json.dumps({
        'schema_version': 1,
        'control': {'version': '0.1.83', 'packages': [
            {'platform': 'linux-x86_64', 'version': '0.1.83', 'url': ctrl_name, 'sha256': '3' * 64, 'size': 96812207},
        ]},
        'engine': {'packages': [
            {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'version': '0.1.83',
             'url': eng_name, 'sha256': '1' * 64, 'size': 637608286},
        ]},
        'shape_engines': {'packages': [
            {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'shape': 'q4_lite', 'version': '0.1.79',
             'min_runtime': None, 'url': 'https://github.com/Niko1221/Strata/releases/download/v0.2.30/strata-q4-lite-0.1.79-linux-x86_64-cuda-cuda13.tar.gz',
             'sha256': '9' * 64, 'size': 779599156},
            {'platform': 'linux-x86_64', 'backend': 'cuda', 'variant': 'cuda13', 'shape': 'q4_lite', 'version': '0.1.83',
             'min_runtime': '0.1.81', 'url': q4_name, 'sha256': '2' * 64, 'size': 555937360},
        ]},
    }).encode()
    feed_meta = {
        'tag_name': 'v0.2.33', 'draft': False, 'prerelease': False,
        'assets': [
            {'name': 'strata-feed.json', 'browser_download_url': base_dl + 'strata-feed.json', 'size': len(feed_bytes), 'digest': 'sha256:' + hashlib.sha256(feed_bytes).hexdigest()},
            {'name': q4_name, 'browser_download_url': base_dl + q4_name, 'size': 555937360, 'digest': 'sha256:' + '2' * 64},
            {'name': ctrl_name, 'browser_download_url': base_dl + ctrl_name, 'size': 96812207, 'digest': 'sha256:' + '3' * 64},
        ],
    }
    class FeedFetcher:
        def fetch(self, *a, **k):
            return json.dumps(feed_meta).encode()
    from agent_rocko.strata_release_preparation import _select_feed_components
    eng_v, ctrl_v, eng_asset, ctrl_asset = _select_feed_components(
        source, feed_meta, {a['name']: a for a in feed_meta['assets']},
        fetcher=FeedFetcher(), feed_reader=lambda url: feed_bytes,
    )
    assert eng_v == '0.1.83'
    assert ctrl_v == '0.1.83'
    assert eng_asset['url'].endswith(q4_name)
    assert ctrl_asset['url'].endswith(ctrl_name)




