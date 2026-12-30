"""Freeze a publisher's headless native runtime into the ordinary pack installer.

No desktop installer, service, downloaded shell command or model is executed.
The reviewed publisher digest and AR's own launch adapter identify the input.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import time
from urllib.parse import quote

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .native_cli_updates import BoundedNativeCliUpdateFetcher
from .native_release_preparation import _check, _digest_file, download_release_input
from .upstream_component_releases import validate_resolved_release

COMPONENTS = frozenset({'inference.magnitude', 'inference.tqllm', 'inference.maya'})
RECIPE = 'magnitude-linux-asset'
MAX_DOWNLOAD = 2 * 1024**3
MAX_EXPANDED = 4 * 1024**3


def adapter():
    return Path(__file__).with_name('native_inference_launcher.py').read_bytes()


def review(release, *, architecture, fetcher=None):
    release = validate_resolved_release(release)
    if release['component_id'] == 'inference.tqllm':
        from .tqllm_release_preparation import review as source_review
        return source_review(release, architecture=architecture)
    if release['component_id'] == 'inference.maya':
        from .maya_release_preparation import review as maya_review
        return maya_review(release, architecture=architecture)
    if release['component_id'] not in COMPONENTS or architecture != 'x86_64' or release['channel'] != 'stable':
        raise ValueError('Magnitude current installation requires an exact published Linux x86_64 release')
    tag = quote(release['upstream_ref'], safe='')
    fetcher = fetcher or BoundedNativeCliUpdateFetcher()
    payload = loads_bounded_json(fetcher.fetch(
        'https://api.github.com/repos/magnitudedev/magnitude/releases/tags/' + tag,
        accept='application/json', timeout_seconds=3), max_bytes=1024**2)
    name = 'magnitude-icn-base-linux-x64-gnu.tar.gz'
    choices = [a for a in payload.get('assets', []) if a.get('name') == name]
    if payload.get('tag_name') != release['upstream_ref'] or payload.get('draft') is not False or len(choices) != 1:
        raise ValueError('No single official headless Magnitude asset matches this release')
    asset = choices[0]
    result = {'schema_version':1, 'release':release, 'architecture':architecture, 'recipe':RECIPE,
        'cuda':True, 'asset':{'url':asset.get('browser_download_url'), 'bytes':asset.get('size'),
            'sha256':str(asset.get('digest', '')).removeprefix('sha256:'),
            'release_ref':release['upstream_ref'], 'release_prerelease':payload.get('prerelease')},
        'adapter_sha256':hashlib.sha256(adapter()).hexdigest(),
        'download_bytes_upper_bound':asset.get('size', 0) + 256 * 1024,
        'expanded_bytes_upper_bound':MAX_EXPANDED, 'may_compile':False,
        'working_runtime_unchanged_during_preparation':True}
    return validate_review(result)


def validate_review(value):
    if isinstance(value, dict) and value.get('recipe') == 'tqllm-cmake':
        from .tqllm_release_preparation import validate_review as source_validate
        return source_validate(value)
    if isinstance(value, dict) and value.get('recipe') == 'maya-cmake':
        from .maya_release_preparation import validate_review as maya_validate
        return maya_validate(value)
    fields = {'schema_version','release','architecture','recipe','cuda','asset','adapter_sha256',
        'download_bytes_upper_bound','expanded_bytes_upper_bound','may_compile','working_runtime_unchanged_during_preparation'}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('Native pack preparation fields differ')
    source = validate_resolved_release(value['release'])
    asset = value['asset']
    url = 'https://github.com/magnitudedev/magnitude/releases/download/' + quote(source['upstream_ref'], safe='/') + '/magnitude-icn-base-linux-x64-gnu.tar.gz'
    if (type(value['schema_version']) is not int or value['schema_version'] != 1 or value['recipe'] != RECIPE
            or source['component_id'] not in COMPONENTS or source['channel'] != 'stable'
            or value['architecture'] != 'x86_64' or value['cuda'] is not True or value['may_compile'] is not False
            or value['working_runtime_unchanged_during_preparation'] is not True
            or value['adapter_sha256'] != hashlib.sha256(adapter()).hexdigest()
            or not isinstance(asset, dict) or set(asset) != {'url','bytes','sha256','release_ref','release_prerelease'}
            or asset['url'] != url or asset['release_ref'] != source['upstream_ref']
            or type(asset['release_prerelease']) is not bool
            or type(asset['bytes']) is not int or not 0 < asset['bytes'] <= MAX_DOWNLOAD
            or not isinstance(asset['sha256'], str) or re.fullmatch('[0-9a-f]{64}', asset['sha256']) is None
            or value['download_bytes_upper_bound'] != asset['bytes'] + 256 * 1024
            or value['expanded_bytes_upper_bound'] != MAX_EXPANDED):
        raise ValueError('Native pack differs from the exact reviewed publisher release')
    return value


def source_identity(value):
    if value['recipe'] == 'tqllm-cmake':
        from .tqllm_release_preparation import source_identity as source_identity_value
        return source_identity_value(value)
    if value['recipe'] == 'maya-cmake':
        from .maya_release_preparation import source_identity as maya_source_identity
        return maya_source_identity(value)
    return json.dumps({k:value['release'][k] for k in ('component_id','version','revision','source_url')}
        | {'architecture':value['architecture'], 'asset_sha256':value['asset']['sha256'],
            'adapter_sha256':value['adapter_sha256'],
            'normalizer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}, sort_keys=True, separators=(',', ':')).encode()


def binary_identity(data):
    """Use the publisher's build identity, not its shorter package version."""
    value=loads_bounded_json(data,max_bytes=65536)
    if not isinstance(value,dict):
        raise ValueError('Magnitude native identity is not an object')
    version=value.get('version');build=value.get('native_build');api_version=value.get('api_version')
    if (not isinstance(version,str) or re.fullmatch(r'\d+\.\d+\.\d+[A-Za-z0-9.+_-]*',version)is None or len(version)>128
            or not isinstance(build,str) or not (build==version or build.startswith(version+'+'))
            or re.fullmatch(r'[A-Za-z0-9.+_-]{1,128}',build)is None
            or type(api_version) is not int or api_version not in (1, 2)
            or value.get('target')!='x86_64-unknown-linux-gnu' or value.get('profile')!='release'):
        raise ValueError('Magnitude native build identity is incompatible with the reviewed Linux CUDA runtime')
    if api_version == 1:
        backends=value.get('backends')
        if (not isinstance(backends,list) or not 1<=len(backends)<=16
                or any(not isinstance(item,str)or re.fullmatch('[a-z0-9_-]{1,32}',item)is None for item in backends)
                or 'cuda'not in backends):
            raise ValueError('Magnitude native build identity is incompatible with the reviewed Linux CUDA runtime')
    else:
        capabilities=value.get('capabilities')
        required_caps={'hardware','model_installed','model_residency','chat_streaming'}
        if (not isinstance(capabilities,list) or not 1<=len(capabilities)<=32
                or any(not isinstance(item,str)or re.fullmatch('[a-z0-9_-]{1,48}',item)is None for item in capabilities)
                or not required_caps.issubset(capabilities)):
            raise ValueError('Magnitude native build identity is incompatible with the reviewed Linux CUDA runtime')
    return build


def inspect_archive(path, target, *, cancelled, deadline):
    """Check and materialize only the known ICN layout for non-model probes."""
    members, names, total = [], set(), 0
    target.mkdir()
    with tarfile.open(path, 'r:gz') as archive:
        for row in archive:
            _check(cancelled, deadline)
            name = row.name.rstrip('/')
            part = PurePosixPath(name)
            if len(names) >= 128 or part.is_absolute() or '..' in part.parts or '\\' in name or name in names:
                raise ValueError('Magnitude archive paths or member count differ')
            names.add(name)
            if row.isdir():
                continue
            known = (name in {'bin/magnitude-inference','catalog/model-planner-inputs.bundle','runtime/NVRTC-LICENSE.txt'}
                or re.fullmatch(r'runtime/libnvrtc(?:-builtins)?\.so(?:\.[0-9]+)*', name))
            if not row.isfile() or not known or row.size <= 0 or total + row.size > MAX_EXPANDED:
                raise ValueError('Magnitude archive has an unsupported file or exceeds its expansion bound')
            destination = target.joinpath(*part.parts)
            destination.parent.mkdir(exist_ok=True, parents=True)
            digest = hashlib.sha256()
            count = 0
            with archive.extractfile(row) as source, destination.open('xb') as output:
                while chunk := source.read(1024**2):
                    _check(cancelled, deadline)
                    count += len(chunk)
                    if count > row.size: raise ValueError('Magnitude archive member grew')
                    digest.update(chunk); output.write(chunk)
            if count != row.size: raise ValueError('Magnitude archive member was truncated')
            mode = 0o500 if name == 'bin/magnitude-inference' else 0o400
            destination.chmod(mode)
            members.append({'source':name,'path':name,'bytes':count,'sha256':digest.hexdigest(),'mode':mode})
            total += count
    if not {'bin/magnitude-inference','catalog/model-planner-inputs.bundle','runtime/NVRTC-LICENSE.txt'} <= names:
        raise ValueError('Magnitude archive is missing a required runtime member')
    return members


class NativePackReleasePreparer:
    review = staticmethod(review)

    def __init__(self, *, runner, request_factory=None, downloader=None):
        self.runner, self.downloader = runner, downloader or download_release_input
        self.request_factory = request_factory or (lambda phase, timeout: phase)

    def prepare(self, value, directory, *, architecture, cancellation, timeout_seconds=1800,
                max_build_jobs=1, progress=lambda **_:None):
        from .component_packs import validate_component_pack_lock
        if value.get('recipe') == 'tqllm-cmake':
            from .tqllm_release_preparation import TqllmReleasePreparer
            return TqllmReleasePreparer(runner=self.runner, request_factory=self.request_factory, downloader=self.downloader).prepare(
                value, directory, architecture=architecture, cancellation=cancellation, timeout_seconds=timeout_seconds,
                max_build_jobs=max_build_jobs, progress=progress)
        if value.get('recipe') == 'maya-cmake':
            from .maya_release_preparation import MayaReleasePreparer
            return MayaReleasePreparer(runner=self.runner, request_factory=self.request_factory, downloader=self.downloader).prepare(
                value, directory, architecture=architecture, cancellation=cancellation, timeout_seconds=timeout_seconds,
                max_build_jobs=max_build_jobs, progress=progress)
        validate_review(value)
        directory = Path(directory).absolute()
        if architecture != value['architecture'] or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
            raise ValueError('Native pack preparation architecture or time bound differs')
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError('Native pack preparation requires fresh owned staging')
        parent = next(p for p in directory.parents if p.exists())
        if shutil.disk_usage(parent).free < value['download_bytes_upper_bound'] + 2 * MAX_EXPANDED + 1024**3:
            raise RuntimeError('Insufficient disk headroom for native runtime staging and installation; nothing was downloaded')
        directory.mkdir(parents=True, mode=0o700)
        deadline, cancelled = time.monotonic() + timeout_seconds, cancellation.is_set
        asset, source = value['asset'], value['release']
        archive = directory / 'runtime.tar.gz'
        self.downloader(asset['url'], archive, maximum_bytes=MAX_DOWNLOAD,
            expected_bytes=asset['bytes'], expected_sha256=asset['sha256'],
            deadline=deadline, cancelled=cancelled, progress=progress)
        tree = directory / 'probe'
        members = inspect_archive(archive, tree, cancelled=cancelled, deadline=deadline)
        license_path = directory / 'LICENSE.txt'
        self.downloader('https://raw.githubusercontent.com/magnitudedev/magnitude/' + source['revision'] + '/LICENSE',
            license_path, maximum_bytes=256 * 1024, deadline=deadline, cancelled=cancelled, progress=progress,
            allowed_hosts={'raw.githubusercontent.com'})
        run = self.runner.run('version-probe', [str(tree/'bin/magnitude-inference'), 'version','--json'], cwd=tree,
            timeout_seconds=max(1, min(30, int(deadline-time.monotonic()))), cancellation=cancellation,
            environment_overrides={'LD_LIBRARY_PATH':str(tree/'runtime')})
        _check(cancelled, deadline)
        if run.status != 'completed' or run.returncode != 0:
            raise ValueError('Magnitude native version probe failed or returned an unsupported result')
        version_raw = read_bounded_bytes(Path(run.log_path), max_bytes=65536)
        text = binary_identity(version_raw)
        api_version = json.loads(version_raw).get('api_version', 1)
        _check(cancelled, deadline)
        help_run = self.runner.run('help-probe', [str(tree/'bin/magnitude-inference'), 'serve', '--help'], cwd=tree,
            timeout_seconds=max(1,min(30,int(deadline-time.monotonic()))),cancellation=cancellation,
            environment_overrides={'LD_LIBRARY_PATH':str(tree/'runtime')})
        _check(cancelled, deadline)
        if help_run.status != 'completed' or help_run.returncode != 0:
            raise ValueError('Current Magnitude release lacks AR required headless launch controls')
        help_text = read_bounded_bytes(Path(help_run.log_path), max_bytes=256*1024)
        required_flags = (b'--bind', b'--instance-id', b'--installation', b'--model-store', b'--cache-root')
        if api_version == 1:
            required_flags = (*required_flags, b'--hf-cache')
        if any(flag not in help_text for flag in required_flags):
            raise ValueError('Current Magnitude release lacks AR required headless launch controls')
        inputs = directory / 'inputs'; inputs.mkdir()
        files, paths = [], {}
        def add(path, relative, origin, *, role='content', executable=False):
            digest = _digest_file(path)
            files.append({'relative_path':relative,'source_uri':origin,'size_bytes':path.stat().st_size,
                'sha256':digest,'role':role,'media_type':'application/octet-stream','executable':executable,
                'license_id':'magnitude-runtime-notices'})
            paths[digest] = str(path)
            return digest
        def generated(relative, data, **kwargs):
            path = inputs / str(len(files)); path.write_bytes(data)
            return add(path, relative, 'ar-derived:sha256:' + _digest_file(path), **kwargs)
        add(archive, 'inputs/runtime.tar.gz', asset['url'])
        generated('bin/magnitude', adapter(), executable=True)
        generated('inputs/installation.json', json.dumps({'schemaVersion': 1, 'nativeBuild': text}).encode())
        generated('inputs/ar-runtime-meta.json', json.dumps({'apiVersion': api_version}).encode())
        generated('preparation/source-release.json', source_identity(value))
        notice = license_path.read_bytes() + b'\n\nNVIDIA NVRTC:\n' + (tree/'runtime/NVRTC-LICENSE.txt').read_bytes()
        notice_sha = generated('licenses/runtime-notices.txt', notice, role='license')
        sbom_sha = generated('sbom.json', json.dumps({'bomFormat':'CycloneDX','specVersion':'1.5','version':1,
            'components':[{'type':'library','name':'magnitude','version':source['version']}]}).encode(), role='sbom')
        lock = {'schema_version':1,'entry_category':'component','entry_id':source['component_id'],
            'version':source['version'],'ref':source['revision'],'activation':'native_inference_runtime',
            'python':{'version':'3.14.7','installation_mode':'direct','virtual_environment':False},
            'files':files,'licenses':[{'id':'magnitude-runtime-notices','spdx_expression':'LicenseRef-Upstream-Runtime-Notices',
                'acceptance_required':True,'notice_sha256':notice_sha}],
            'sbom':{'file':'sbom.json','format':'cyclonedx-json','sha256':sbom_sha},
            'gpu_execution_required':True,
            'qualification_evidence_sha256':hashlib.sha256(json.dumps({'source':source_identity(value).decode(),
                'members':members,'probes':[run.as_dict(),help_run.as_dict()]}, sort_keys=True).encode()).hexdigest(),
            'isolated_runtime':{'engine':'magnitude','archives':[{'file':'inputs/runtime.tar.gz','format':'tar.gz','members':members}],
                'copies':[{'file':'inputs/installation.json','path':'installation.json','mode':0o400},
                    {'file':'inputs/ar-runtime-meta.json','path':'ar-runtime-meta.json','mode':0o400}],
                'probe':{'path':'bin/magnitude-inference','arguments':['version','--json'],'contains':text,'returncodes':[0]},
                'max_expanded_files':256,'max_expanded_bytes':sum(r['bytes'] for r in members)+1024**2,
                'timeout_seconds':min(timeout_seconds,1800)}}
        return {'lock':validate_component_pack_lock(lock),'paths_by_sha256':paths,'process_evidence':[run.as_dict(),help_run.as_dict()]}
