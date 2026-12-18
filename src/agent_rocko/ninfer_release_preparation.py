"""Current published Linux NInfer, normalized for the existing native installer."""
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import time
import zipfile
from urllib.parse import quote,urlsplit

from .bounded_json import loads_bounded_json,read_bounded_bytes
from .native_cli_updates import BoundedNativeCliUpdateFetcher
from .native_release_preparation import _check,_digest_file,_HashingReader,download_release_input
from .qualified_native_component import BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION,validate_qualified_native_component_lock
from .upstream_component_releases import validate_resolved_release
from .product_source import resolve_product_source_root

COMPONENT='inference.ninfer-3090'
RECIPE='ninfer-linux-asset'
MAX_DOWNLOAD=2*1024**3
MAX_EXPANDED=4*1024**3
LOADER=Path(__file__).with_name('ninfer_launch_bridge.py').read_bytes()
# Current Linux release links the CUDA 12.9 batch-copy API. Freeze the latest
# compatible CUDA-12 runtime wheel, not the older bundled CUDA-12.6 library.
CUDA_RUNTIME={'url':'https://files.pythonhosted.org/packages/bc/46/a92db19b8309581092a3add7e6fceb4c301a3fd233969856a8cbf042cd3c/nvidia_cuda_runtime_cu12-12.9.79-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl',
    'bytes':3493179,'sha256':'25bba2dfb01d48a9b59ca474a1ac43c6ebf7011f1b0b8cc44f54eb6ac48a96c3',
    'release_ref':'12.9.79','release_prerelease':False}


def library_support():
    base=validate_qualified_native_component_lock(json.loads(read_bounded_bytes(
        resolve_product_source_root()/'config/product/component-locks/inference.ninfer-3090-linux-x86_64.json',max_bytes=256*1024))).as_dict()
    if base['component_id']!=COMPONENT or base['artifact']['url']!='ar-bundled://product':
        raise ValueError('NInfer support is not the existing qualified local runtime closure')
    required={'bin/libcublas.so.12','bin/libcublasLt.so.12','bin/libcurl.so.4'}
    rows=[r for r in base['payloads'] if r['install_path'] in required or r['install_path'].startswith('notices/')]
    if not required<={r['install_path'] for r in rows}:raise ValueError('NInfer local runtime support is incomplete')
    identity=hashlib.sha256(json.dumps({'payloads':rows,'loader_sha256':hashlib.sha256(LOADER).hexdigest()},sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return base,rows,identity


def support_archive(base,cancelled=None):
    roots=[resolve_product_source_root()/'config/product/native-artifacts']
    control=os.environ.get('AGENT_ROCKO_SOURCE_UPDATE_ROOT')
    if control:
        control=Path(control)
        if control.name=='application-source' and control.parent.name=='guardian-state':
            roots.append(control.parent.parent/'config/product/native-artifacts')
    archive=next((root/base['artifact']['file_name'] for root in roots if (root/base['artifact']['file_name']).is_file()
        and not (root/base['artifact']['file_name']).is_symlink()
        and (root/base['artifact']['file_name']).resolve()==(root/base['artifact']['file_name']).absolute()
        and (root/base['artifact']['file_name']).stat().st_size==base['artifact']['bytes']),None)
    if archive is None:archive=_payload_archive(base,cancelled)  # Baby step 8 (W2): None when AR_PAYLOAD_HOME is 0.
    if archive is None:raise RuntimeError('NInfer needs its pinned CUDA 12.8/curl support asset; keep the portable config assets with AR')
    return archive


def _payload_archive(base,cancelled=None):
    from .payload_home import PayloadFile,PayloadHome,PayloadRefused,enabled
    if not enabled():return None
    artifact=base['artifact']
    try:item=PayloadFile('native-artifacts/'+artifact['file_name'],artifact['sha256'],artifact['bytes'])
    except (KeyError,ValueError):return None
    from .shared_dependency_graph import _payload_log
    try:return PayloadHome.from_environment(operation_log=_payload_log()).fetch(item,cancelled)  # W2b
    except PayloadRefused as refusal:
        prefix='NInfer needs its pinned CUDA 12.8/curl support asset; keep the portable config assets with AR. ' if refusal.reason=='not_found' else ''
        raise RuntimeError(prefix+str(refusal)) from None


def retain_library_support(tree,*,cancelled,deadline):
    """Copy only individually verified libraries/notices, never the old engine."""
    base,rows,identity=library_support()
    archive=support_archive(base,cancelled)
    needed={r['archive_path']:r for r in rows};found=set();total=count=0
    with tarfile.open(archive,'r|gz') as original:
        for member in original:
            _check(cancelled,deadline)
            total+=member.size;count+=1
            if total>8*1024**3 or count>8192:raise ValueError('NInfer local support archive exceeds its safety bound')
            if member.name not in needed:continue
            row=needed[member.name]
            if member.name in found or not member.isfile() or member.size!=row['bytes']:
                raise ValueError('NInfer support member differs from its exact qualified row')
            destination=tree/row['install_path'];destination.parent.mkdir(parents=True,exist_ok=True)
            with original.extractfile(member) as source,destination.open('xb') as output:
                reader=_HashingReader(source,cancelled,deadline)
                shutil.copyfileobj(reader,output,length=1024**2)
            if reader.digest.hexdigest()!=row['sha256'] or destination.stat().st_size!=row['bytes']:
                raise ValueError('NInfer runtime support failed its per-file integrity check')
            destination.chmod(row['mode']);found.add(member.name)
    if found!=set(needed):raise ValueError('NInfer qualified runtime support is missing an input')
    return identity


def review(source,*,architecture,fetcher=None):
    source=validate_resolved_release(source)
    if source['component_id']!=COMPONENT or architecture!='x86_64' or source['channel']!='stable':
        raise ValueError('NInfer current installation needs a published Linux x86_64 release')
    repo='/'.join(urlsplit(source['source_url']).path.split('/')[1:3])
    metadata=loads_bounded_json((fetcher or BoundedNativeCliUpdateFetcher()).fetch(
        f'https://api.github.com/repos/{repo}/releases/tags/'+quote(source['upstream_ref'],safe=''),
        accept='application/json',timeout_seconds=3),max_bytes=1024**2)
    name='ninfer-rtx3090-linux-x64-'+source['version']+'.tar.gz'
    matches=[r for r in metadata.get('assets',[]) if r.get('name')==name]
    if (metadata.get('tag_name')!=source['upstream_ref'] or metadata.get('draft') is not False
            or metadata.get('prerelease') is not False or len(matches)!=1):
        raise ValueError('This frozen NInfer release has no single official Linux archive; refresh the Linux release review')
    row=matches[0]
    value={'schema_version':1,'release':source,'architecture':architecture,'recipe':RECIPE,'cuda':True,
        'asset':{'url':row.get('browser_download_url'),'bytes':row.get('size'),
            'sha256':str(row.get('digest','')).removeprefix('sha256:'),'release_ref':source['upstream_ref'],'release_prerelease':False},
        'runtime_asset':dict(CUDA_RUNTIME),'download_bytes_upper_bound':row.get('size')+CUDA_RUNTIME['bytes'],'expanded_bytes_upper_bound':MAX_EXPANDED,
        'runtime_support_sha256':library_support()[2],
        'may_compile':False,'working_runtime_unchanged_during_preparation':True}
    return validate_review(value)


def validate_review(value):
    fields={'schema_version','release','architecture','recipe','cuda','asset','download_bytes_upper_bound',
        'expanded_bytes_upper_bound','may_compile','working_runtime_unchanged_during_preparation','runtime_support_sha256','runtime_asset'}
    if not isinstance(value,dict) or set(value)!=fields:raise ValueError('NInfer review fields differ')
    source=validate_resolved_release(value['release'])
    repo='/'.join(urlsplit(source['source_url']).path.split('/')[1:3])
    asset=value['asset']
    prefix='https://github.com/'+repo+'/releases/download/'+quote(source['upstream_ref'],safe='')+'/'
    if (source['component_id']!=COMPONENT or source['channel']!='stable'
            or value['architecture']!='x86_64' or type(value['schema_version']) is not int or value['schema_version']!=1
            or value['recipe']!=RECIPE or value['cuda'] is not True or value['may_compile'] is not False
            or value['working_runtime_unchanged_during_preparation'] is not True
            or value['runtime_support_sha256']!=library_support()[2]
            or not isinstance(asset,dict) or set(asset)!={'url','bytes','sha256','release_ref','release_prerelease'}
            or asset['url']!=prefix+'ninfer-rtx3090-linux-x64-'+source['version']+'.tar.gz'
            or asset['release_ref']!=source['upstream_ref'] or asset['release_prerelease'] is not False
            or type(asset['bytes']) is not int or not 0<asset['bytes']<=MAX_DOWNLOAD
            or not isinstance(asset['sha256'],str) or re.fullmatch('[0-9a-f]{64}',asset['sha256']) is None
            or value['runtime_asset']!=CUDA_RUNTIME or value['download_bytes_upper_bound']!=asset['bytes']+CUDA_RUNTIME['bytes']
            or value['expanded_bytes_upper_bound']!=MAX_EXPANDED):
        raise ValueError('NInfer review differs from its exact published Linux archive')
    return value


def snapshot(tree,output,*,help_output,cancelled,deadline):
    candidates=[p for p in tree.rglob('*') if p.name in {'ninfer-serve','ninfer-server'} and p.is_file()]
    if len(candidates)!=1:raise ValueError('NInfer archive must contain exactly one native server')
    selected={'bin/ninfer.real':candidates[0]}
    libraries={}
    for path in tree.rglob('*'):
        _check(cancelled,deadline)
        if not path.is_file():continue
        resolved=path.resolve(strict=True)
        if not resolved.is_relative_to(tree.resolve()):raise ValueError('NInfer payload escaped its archive')
        if re.fullmatch(r'lib[A-Za-z0-9_+.-]+\.so\.[0-9.]+',path.name):
            if path.name.startswith('libcuda.so.'):continue  # Use the host's matching driver.
            old=libraries.get(resolved)
            if old is None or len(path.name)<len(old.name):libraries[resolved]=path
    for path in libraries.values():
        name='bin/'+path.name
        if name in selected and _digest_file(selected[name])!=_digest_file(path):raise ValueError('NInfer runtime libraries conflict')
        selected[name]=path
    for path in tree.rglob('*'):
        if path.is_file() and re.search(r'(?i)(license|copying|copyright)',path.name) and 0<path.stat().st_size<=256*1024:
            selected['notices/'+str(len(selected))+'-'+path.name]=path
    loader=tree.parent/'ar-ninfer-loader'
    loader.write_bytes(LOADER)
    selected['bin/ninfer']=loader
    help_file=tree.parent/'qualified-help.txt';help_file.write_bytes(help_output)
    selected['share/agent-rocko/llama-server-help.txt']=help_file
    if len(selected)>64 or sum(p.stat().st_size for p in selected.values())>MAX_EXPANDED:
        raise ValueError('NInfer normalized runtime exceeds its reviewed bounds')
    rows=[]
    with tarfile.open(output,'w:gz',compresslevel=1) as archive:
        for name,path in sorted(selected.items()):
            _check(cancelled,deadline)
            info=tarfile.TarInfo(name);info.size=path.stat().st_size;info.mode=0o755 if name in {'bin/ninfer','bin/ninfer.real'} else 0o644
            with path.open('rb') as stream:
                reader=_HashingReader(stream,cancelled,deadline);archive.addfile(info,reader)
                if stream.read(1):raise ValueError('NInfer payload grew while snapshotting')
            rows.append({'archive_path':name,'install_path':name,'bytes':info.size,'sha256':reader.digest.hexdigest(),'mode':info.mode})
    return rows


class NinferReleasePreparer:
    def __init__(self,*,runner,downloader=None):self.runner,self.downloader=runner,downloader or download_release_input

    def prepare(self,value,directory,*,architecture,cancellation,timeout_seconds=895,max_build_jobs=1,progress=lambda **_:None):
        from .isolated_python_runtime import extract_owned_archive
        validate_review(value)
        if architecture!='x86_64' or type(timeout_seconds) is not int or not 1<=timeout_seconds<=3600:
            raise ValueError('NInfer preparation architecture or time bound differs')
        directory=Path(directory).absolute()
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError('NInfer preparation needs fresh owned staging')
        parent=next(p for p in directory.parents if p.exists())
        required_space=value['asset']['bytes']+3*MAX_EXPANDED
        if shutil.disk_usage(parent).free<required_space:
            raise RuntimeError('Insufficient disk headroom for reviewed NInfer staging; nothing was downloaded')
        support_archive(library_support()[0],cancellation.is_set)  # Refuse absent prerequisites before the publisher download.
        if shutil.disk_usage(parent).free<required_space:
            raise RuntimeError('Insufficient disk headroom for reviewed NInfer staging after checking support; the publisher archive was not downloaded')
        directory.mkdir(parents=True,mode=0o700)
        deadline=time.monotonic()+timeout_seconds;cancelled=cancellation.is_set
        asset=value['asset'];source=value['release'];input_path=directory/'publisher.tar.gz'
        self.downloader(asset['url'],input_path,maximum_bytes=MAX_DOWNLOAD,expected_bytes=asset['bytes'],
            expected_sha256=asset['sha256'],deadline=deadline,cancelled=cancelled,progress=progress)
        progress(phase='unpacking',message='Checking current NInfer native files')
        tree=directory/'publisher';extract_owned_archive(input_path,tree,max_files=8192,max_bytes=MAX_EXPANDED)
        support_identity=retain_library_support(tree,cancelled=cancelled,deadline=deadline)
        runtime=value['runtime_asset'];wheel=directory/'cuda-runtime.whl'
        self.downloader(runtime['url'],wheel,maximum_bytes=runtime['bytes'],expected_bytes=runtime['bytes'],
            expected_sha256=runtime['sha256'],deadline=deadline,cancelled=cancelled,progress=progress,
            allowed_hosts=frozenset({'files.pythonhosted.org'}))
        with zipfile.ZipFile(wheel) as archive:
            members=[m for m in archive.infolist() if m.filename=='nvidia/cuda_runtime/lib/libcudart.so.12'
                or re.search(r'(?i)(license|copying|copyright)',m.filename.rsplit('/',1)[-1])]
            if len({m.filename for m in members})!=len(members) or not any(m.filename.endswith('/libcudart.so.12') for m in members):
                raise ValueError('Current CUDA runtime wheel is missing its exact native library')
            for index,member in enumerate(members):
                if member.file_size>8*1024**2:raise ValueError('CUDA runtime member exceeds its bound')
                target=tree/('bin/libcudart.so.12' if member.filename.endswith('/libcudart.so.12') else 'notices/cuda-runtime-'+str(index)+'.txt')
                target.parent.mkdir(exist_ok=True,parents=True)
                with archive.open(member) as input_file,target.open('xb') as output_file:
                    shutil.copyfileobj(input_file,output_file,length=1024**2)
        servers=[p for p in tree.rglob('*') if p.name in {'ninfer-serve','ninfer-server'} and p.is_file()]
        if len(servers)!=1:raise ValueError('NInfer archive has no single supported server')
        server=servers[0]
        libraries={str(p.parent) for p in tree.rglob('*.so*') if p.is_file()}
        environment={'LD_LIBRARY_PATH':':'.join(sorted(libraries))}
        runs=[]
        for phase,argument in [('version-probe','--version'),('help-probe','--help')]:
            _check(cancelled,deadline)
            result=self.runner.run(phase,[str(server),argument],cwd=tree,
                timeout_seconds=max(1,min(30,int(deadline-time.monotonic()))),cancellation=cancellation,
                environment_overrides=environment)
            if result.status!='completed' or result.returncode!=0:raise ValueError('NInfer '+phase+' failed; working runtime unchanged')
            runs.append(result)
        version=read_bounded_bytes(Path(runs[0].log_path),max_bytes=65536)
        help_text=read_bounded_bytes(Path(runs[1].log_path),max_bytes=256*1024)
        required=(b'--host',b'--port',b'--model-id',b'--max-context',b'--kv-capacity',b'--max-concurrency',
            b'--max-pending-requests',b'--prefill-chunk',b'--kv-dtype',b'--device-state-slots',
            b'--device',b'--host-context-mib',b'--max-request-mib',b'--media-cache-mib',b'--media-live-mib',
            b'--media-preprocess-threads',b'--response-store-max-records',b'--response-store-max-mib',
            b'--default-max-tokens',b'--max-output-tokens',b'--greedy')
        if not version or any(flag not in help_text for flag in required):raise ValueError('Current NInfer release lacks AR required launch controls')
        output=directory/'prepared-runtime.tar.gz'
        payloads=snapshot(tree,output,help_output=help_text,cancelled=cancelled,deadline=deadline)
        lock=validate_qualified_native_component_lock({'schema_version':BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION,
            'component_id':COMPONENT,'platform':'linux','architecture':architecture,
            'target':{'version':source['version'],'ref':source['revision']},
            'artifact':{'file_name':output.name,'url':'ar-bundled://product','bytes':output.stat().st_size,
                'sha256':_digest_file(output),'format':'tar.gz','member_policy':'exact_members'},
            'payloads':payloads,'probe':{'executable':'bin/ninfer','arguments':['--version'],
                'expected_stdout_utf8':version.decode(),'timeout_seconds':30},
            'qualification':{'status':'qualified','qualified_at':datetime.now(timezone.utc).isoformat(),
                'source_authority':asset['url'],'evidence':['prepared-input-sha256:'+asset['sha256'],
                    'prepared-support-sha256:'+support_identity,'prepared-runtime-sha256:'+runtime['sha256'],
                    *[phase+'-process-log-sha256:'+r.log_sha256 for phase,r in zip(('version','help'),runs)]]}})
        return {'lock':lock.as_dict(),'artifact_path':str(output),'process_evidence':[r.as_dict() for r in runs]}
