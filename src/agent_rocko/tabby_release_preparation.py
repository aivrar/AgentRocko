"""Current Tabby source with its own declared ExLlama/Torch wheel pairing.

Only the Linux/Python ABI's known direct-wheel declarations are accepted. The
existing AR-owned launch bridge and hash-pinned portable compiler support are
reused; old Tabby source from that support archive is never copied.
"""
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import tarfile
import tomllib
from urllib.parse import unquote,urlsplit

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import parse_wheel_filename
from packaging.version import Version

from .bounded_json import read_bounded_bytes
from .native_release_preparation import _check,_digest_file,unpack_release_source
from .product_source import resolve_product_source_root


def support_lock():
    from .component_packs import validate_component_pack_lock
    value=validate_component_pack_lock(json.loads(read_bounded_bytes(resolve_product_source_root()/'config/product/component-packs/inference.exllamav3-linux-x86_64.json',max_bytes=4*1024**2)))
    if value['entry_id']!='inference.exllamav3' or value['isolated_runtime']['engine']!='exllamav3':
        raise ValueError('Portable compiler support does not belong to the existing ExLlama recipe')
    return value


def local_input(row):
    prefix='ar-bundled://product/'
    if not row['source_uri'].startswith(prefix):raise ValueError('Compiler support is not an AR-owned pinned input')
    relative=row['source_uri'][len(prefix):]
    if not relative.startswith('config/product/component-pack-assets/') or '..' in Path(relative).parts:
        raise ValueError('Compiler support path differs')
    roots=[resolve_product_source_root()]
    control=os.environ.get('AGENT_ROCKO_SOURCE_UPDATE_ROOT')
    if control:
        # The guardian already translates its own control root through WSLENV.
        # This fallback reads only the exact hash-pinned asset, never source code.
        control=Path(control)
        if control.name=='application-source' and control.parent.name=='guardian-state':roots.append(control.parent.parent)
    for root in roots:
        path=root/relative
        if (not path.is_symlink() and path.is_file() and path.resolve()==path.absolute()
                and path.stat().st_size==row['size_bytes'] and _digest_file(path)==row['sha256']):return path
    raise RuntimeError('The exact portable compiler support asset is unavailable; keep the colocated config assets with this portable app. No runtime was changed.')


def paired_requirements(project, *, python_version):
    from .python_release_preparation import registry_requirements
    environment=default_environment()
    environment.update(os_name='posix',sys_platform='linux',platform_machine='x86_64',platform_system='Linux',
        python_version='3.12',python_full_version=python_version,implementation_version=python_version,extra='')
    base=registry_requirements('\n'.join(project['project']['dependencies']))
    extra=project['project']['optional-dependencies']['cu13']
    direct={};required={};lines=[]
    for text in extra:
        req=Requirement(text)
        if req.marker is not None and not req.marker.evaluate(environment):continue
        if req.url is None:
            lines.append(registry_requirements(str(req)).strip());continue
        parsed=urlsplit(req.url)
        filename=unquote(parsed.path.rsplit('/',1)[-1])
        name,version,_,tags=parse_wheel_filename(filename)
        if (parsed.scheme!='https' or parsed.port not in (None,443) or parsed.username or parsed.password
                or parsed.fragment or parsed.query or name not in {'torch','exllamav3'} or name in direct
                or not any(t.interpreter=='cp312' and t.abi=='cp312' and t.platform in {'linux_x86_64','manylinux_2_28_x86_64'} for t in tags)):
            raise ValueError('Tabby direct wheel does not match the known Linux ABI/pair')
        if name=='torch':
            if parsed.hostname!='download.pytorch.org' or not parsed.path.startswith('/whl/cu130/torch-'):
                raise ValueError('Tabby Torch wheel left its official CUDA track')
        elif (parsed.hostname!='github.com' or re.fullmatch(
                r'/turboderp-org/exllamav3/releases/download/v[0-9.]+/exllamav3-[^/]+\.whl',parsed.path) is None):
            raise ValueError('Tabby ExLlama wheel left its official publisher')
        direct[name]=req.url;required[name]=str(version);lines.append(f'{name} @ {req.url}')
    if set(direct)!={'torch','exllamav3'}:raise ValueError('Tabby does not declare one exact compatible ExLlama/Torch pair')
    # Preserve the known compiler/runtime minor pairing, independently of the
    # selected Tabby source. Unpinned CUDA compiler upgrades can break JIT.
    if 'torch'+Version(required['torch']).base_version not in (Version(required['exllamav3']).local or ''):
        raise ValueError('Tabby ExLlama and Torch native ABI versions differ')
    compiler_packages=support_lock()['isolated_runtime']['packages']
    for name in ('nvidia-cuda-nvcc','nvidia-cuda-crt','nvidia-cuda-cccl','nvidia-nvvm'):
        version=compiler_packages[name]
        required[name]=version;lines.append(name+'=='+version)
    return base+'\n'+'\n'.join(lines)+'\n',required,frozenset(direct.values())


def prepare_support(review,directory,*,downloader,cancelled,deadline,progress):
    from .python_release_preparation import PYTHON_VERSION
    base=support_lock()
    row=next(r for r in base['files'] if r['relative_path']==base['isolated_runtime']['support_archive'])
    compiler=local_input(row)  # Refuse missing prerequisites before downloading.
    archive=directory/'tabby-source.tar.gz'
    downloader(review['release']['source_url'],archive,maximum_bytes=64*1024**2,
        deadline=deadline,cancelled=cancelled,progress=progress)
    source=directory/'tabby-source';unpack_release_source(archive,source,cancelled=cancelled,deadline=deadline)
    project=tomllib.loads(read_bounded_bytes(source/'pyproject.toml',max_bytes=65536).decode())
    requirements,required,direct=paired_requirements(project,python_version=PYTHON_VERSION)
    support=directory/'inputs/source-support.tar.gz'
    with tarfile.open(support,'w:gz',compresslevel=1) as out:
        with tarfile.open(compiler,'r:gz') as original:
            total=count=0
            for member in original:
                _check(cancelled,deadline)
                if not member.name.startswith('support/') or member.isdir():continue
                total+=member.size;count+=1
                if total>1024**3 or count>8192:raise ValueError('Compiler support exceeds its bound')
                if '..' in Path(member.name).parts:raise ValueError('Compiler support contains an unsafe entry')
                if member.issym() or member.islnk():
                    target=member.linkname if member.islnk() else posixpath.join(posixpath.dirname(member.name),member.linkname)
                    target=posixpath.normpath(target)
                    if (member.linkname.startswith('/') or '\\' in member.linkname
                            or target.split('/')[0] not in {'support','python'}):
                        raise ValueError('Compiler support link escapes the owned runtime')
                    out.addfile(member)
                    continue
                if not member.isfile():raise ValueError('Compiler support contains an unsafe entry')
                with original.extractfile(member) as stream:out.addfile(member,stream)
        for path in sorted(source.rglob('*')):
            _check(cancelled,deadline)
            if path.is_file():out.add(path,arcname='tabby/'+path.relative_to(source).as_posix(),recursive=False)
        bridge=Path(__file__).with_name('exllamav3_launch_bridge.py')
        out.add(bridge,arcname='exllamav3-launcher.py',recursive=False)
    launcher_row=next(r for r in base['files'] if r['relative_path']=='bin/exllamav3')
    launcher=local_input(launcher_row).read_bytes()
    license_path=next((source/name for name in ('LICENSE','LICENSE.md','LICENSE.txt','COPYING') if (source/name).is_file()),None)
    if license_path is None:raise ValueError('Current Tabby source is missing its license notice')
    notices=read_bounded_bytes(license_path,max_bytes=128*1024)
    license_id=next(r['notice_sha256'] for r in base['licenses'] if r['id']=='gcc-and-system-library-notices')
    license_row=next(r for r in base['files'] if r['role']=='license' and r['sha256']==license_id)
    notices+=b'\n\nReused portable compiler-support notices (including original bundle attributions):\n'+read_bounded_bytes(local_input(license_row),max_bytes=128*1024)
    return {'support':support,'requirements':requirements,'required':required,'direct':direct,'launcher':launcher,
        'notice':notices,
        'derivation':{'source_uri':review['release']['source_url'],'source_sha256':_digest_file(archive),
            'compiler_sha256':row['sha256'],'bridge_sha256':hashlib.sha256(bridge.read_bytes()).hexdigest()}}
